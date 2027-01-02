from copy import copy
from asyncio import Task

import numpy as np
import operator
import platform
import re
from PySide6.QtCore import (
	QLineF, QMetaObject, QObject, QPoint, QPointF, QRect, QRectF, QSize, QSizeF, Qt, QThread, QTimer,
	Signal, Slot
)
from PySide6.QtGui import (
	QBrush, QColor, QCursor, QFont, QFontMetricsF, QImage, QPainter, QPainterPath, QPainterPathStroker, QPen,
	QLinearGradient, QPixmap, QPolygonF, QTransform, QAction
)
from PySide6.QtWidgets import (
	QGraphicsEffect, QGraphicsItem, QGraphicsItemGroup, QGraphicsLineItem, QGraphicsPixmapItem,
	QGraphicsRectItem,
	QGraphicsSceneDragDropEvent, QGraphicsSceneHoverEvent, QGraphicsSceneMouseEvent, QGraphicsSceneWheelEvent, QMenu,
	QStyleOptionGraphicsItem, QToolTip, QApplication
)
from abc import abstractmethod
from builtins import isinstance
from collections.abc import Mapping
from contextlib import suppress
from datetime import datetime, timedelta
from difflib import get_close_matches
from enum import Enum
from functools import cached_property, partial, reduce
from itertools import zip_longest
from math import inf, prod, sqrt
from rich.repr import auto
from time import perf_counter, time
from types import SimpleNamespace
from typing import (
	Any, Callable, ClassVar, Dict, ForwardRef, Iterable, List, Optional, Protocol, runtime_checkable,
	Sequence, Tuple, Type, TYPE_CHECKING, TypeVar, Union
)
from uuid import uuid4

_GOLDEN = 1.618033988749895   # scipy.constants.golden, without importing scipy at start-up

from LevityDash import LevityDashboard
from LevityDash.lib.plugins import Container, Plugin
from LevityDash.lib.plugins.categories import CategoryItem
from LevityDash.lib.plugins.expressions import Expression, ExpressionError
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.polar.series import derive, number, Series
from LevityDash.lib.plugins.dispatcher import MultiSourceContainer
from LevityDash.lib.plugins.observation import MeasurementTimeSeries, TimeAwareValue, TimeSeriesItem
from LevityDash.lib.plugins.utils import Request
from LevityDash.lib.plugins.plugin import AnySource, SomePlugin
from LevityDash.lib.stateful import DefaultGroup, Stateful, StateProperty
from LevityDash.lib.valuesource import KeySource, openValueSource
from LevityDash.lib.ui.Geometry import (
	Alignment, AlignmentFlag, Axis, Dimension, DimensionType, DisplayPosition, getDPI, length_px, Margins, parseSize,
	Size, size_px
)
from LevityDash.lib.ui.colors import Color, Gradient
from LevityDash.lib.ui.glow import GlowMixin, paintGlow
from LevityDash.lib.ui import shadows
from LevityDash.lib.ui.progressiveblur import ProgressiveBlur, ProgressiveBlurEffect
from LevityDash.lib.ui.text_effect import parse as parseTextEffect
from LevityDash.lib.ui import text_effect
from LevityDash.lib.ui.frontends.PySide import UILogger
from LevityDash.lib.ui.frontends.PySide.Modules.Displays import Surface, GraphItem
from LevityDash.lib.ui.frontends.PySide.Modules.Displays import Text
from LevityDash.lib.ui.frontends.PySide.Modules.Displays import AnnotationText, AnnotationLabels
from LevityDash.lib.ui.frontends.PySide.Modules.Handles.Incrementer import Incrementer, IncrementerGroup
from LevityDash.lib.ui.frontends.PySide.Modules.Handles.MarginHandles import FigureHandles
from LevityDash.lib.ui.frontends.PySide.Modules.Handles.Timeframe import GraphZoom
from LevityDash.lib.ui.frontends.PySide.Modules.Menus import BaseContextMenu, SourceMenu
from LevityDash.lib.ui.frontends.PySide.Modules.Panel import NonInteractivePanel, Panel
from LevityDash.lib.ui.frontends.PySide import itemLifetime
from LevityDash.lib.ui.frontends.PySide.utils import (
	addCrosshair, colorPalette, DebugPaint, DisplayType, EffectPainter, GraphicsItemSignals,
	modifyTransformValues, RendererScene
)
from LevityDash.lib.ticks import formatTick, niceTicks
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.graph_paper import (
	RecorderPaper, RecorderPen, decodePaper, encodePaper,
)
from LevityDash.lib.utils.stardate import formatTime
from LevityDash.lib.utils.data import AxisMetaData, DataTimeRange, findPeaksAndTroughs, gaussianKernel, TimeFrameWindow
from LevityDash.lib.utils.shared import (
	_Panel, camelCase, clamp, clearCacheAttr, closestStringInList, connectSignal, defer, disconnectSignal,
	joinCase,
	LOCAL_TIMEZONE, callOnMainThread, isMainThread, now, run_in_thread, startTimerSafe, stopTimerSafe, thread_safe, timestampToTimezone,
	Unset, Worker
)
from LevityDash.lib.utils.various import DateTimeRange
from unitcorn import Length, Measurement, Time
from unitcorn.derived.precipitation import PrecipitationRate
from unitcorn.length import Centimeter, Millimeter
from unitcorn.time_.time import Hour, Second

if TYPE_CHECKING:
	from LevityDash.lib.ui.frontends.PySide.app import LevityScene

log = UILogger.getChild('Graph')

__all__ = ['GraphItemData', 'Figure', 'GraphPanel', 'MiniGraph']

SMOOTH_TYPES = {'cubic', 'gaussian', 'savgol'}
INTERP_TYPES = {'linear', 'cubic', 'spline'}

# Floors for a mode=remote timeseries fetch (see
# GraphItemData.wireTimeseriesPeriod). A graph's `timeframe` is what it
# *displays*; it scrolls, so the fetch must not be bounded by it. Sized to
# cover any builtin plugin's horizon - OpenMeteo's forecast tops out at 16
# days - since an hourly columnar payload of that length is only a few
# hundred points.
_WIRE_FETCH_LOOKBACK = timedelta(days=-2)
_WIRE_FETCH_HORIZON = timedelta(days=16)


def _uniqueByTime(arr: np.ndarray) -> np.ndarray:
	"""Sort (time, value) rows by time and keep the last row for any repeated time.

	np.unique(axis=0) only drops rows that repeat in both columns, so two samples with the same timestamp and
	different values (the repeated hour when the clocks go back) left a repeated x and the spline raised.
	"""
	arr = arr[np.argsort(arr[:, 0], kind='stable')]
	return arr[np.append(arr[1:, 0] != arr[:-1, 0], True)]


DENSE_SAMPLES_PER_POINT = 4
"""How many source samples per drawing point make a series `dense`. Below this, a resampled line follows the
data closely; above it, averaging (or sampling) between the samples throws away every peak that falls between
two drawing points, so the extremes are kept instead."""


def envelope(x: np.ndarray, y: np.ndarray, period: float) -> tuple[np.ndarray, np.ndarray]:
	"""One point per extreme in each `period`-wide bucket, in time order.

	x must be sorted, one sample per time. Each bucket contributes its lowest and its highest sample (one
	point when they are the same), so a dense series keeps its gusts and spikes instead of being averaged
	into a straight line, and a plot of it reads as a band between them.
	"""
	x = np.asarray(x, dtype=float)
	y = np.asarray(y, dtype=float)
	outX, outY = [], []
	begin, n = 0, len(x)
	while begin < n:
		end = max(int(np.searchsorted(x, x[begin] + period, side='right')), begin + 1)
		segment = y[begin:end]
		low, high = int(np.argmin(segment)), int(np.argmax(segment))
		if low == high:
			orders = (low,)
		elif low < high:
			orders = (low, high)
		else:
			orders = (high, low)
		for index in orders:
			outX.append(x[begin + index])
			outY.append(y[begin + index])
		begin = end
	return np.asarray(outX, dtype=float), np.asarray(outY, dtype=float)


def _isPlainKey(text: str) -> bool:
	"""True for a bare key, False for an expression over keys (or for text that parses as neither)."""
	try:
		return Expression.parse(text).plainKey is not None
	except ExpressionError:
		return True


class TestData:

	@staticmethod
	def generate_random_rainstorm_rate(
		interval: timedelta = timedelta(minutes=15),
		intensity: float = 1,
		timespan: timedelta = timedelta(days=3),
		time_start: datetime = None
	) -> List[TimeSeriesItem]:
		"""
		Generate a random rainstorm with a given intensity and timespan.  The rainstorm will ramp up and down over the timespan.
		Numpy is used to generate the random data.
		:param interval: The interval between rain measurements
		:param intensity: The intensity of the rainstorm
		:param timespan: The timespan of the rainstorm
		:return: A list of rain rates between each interval in mm
		"""
		rainData = np.random.gamma(1, intensity, int(timespan.total_seconds() / interval.total_seconds()))
		rainDataTotals = np.cumsum(rainData)
		rate = []
		time_start = time_start or now()
		intervalWU = Time.Second(interval.total_seconds()).minute
		for i in range(round(timespan.total_seconds() / interval.total_seconds())):
			timestamp = time_start + timedelta(seconds=i * interval.total_seconds())
			value = Millimeter(rainData[i])
			thisRate = PrecipitationRate(value, intervalWU)
			rate.append(TimeSeriesItem(thisRate, timestamp))
		return rate

	@staticmethod
	def generate_random_rainstorm_accumulation(
		interval: timedelta = timedelta(minutes=15),
		intensity: float = 1,
		timespan: timedelta = timedelta(days=3),
		time_start: datetime = None
	) -> List[TimeSeriesItem]:
		"""
		Generate a random rainstorm with a given intensity and timespan.  The rainstorm will ramp up and down over the timespan.
		Numpy is used to generate the random data.
		:param interval: The interval between rain measurements
		:param intensity: The intensity of the rainstorm
		:param timespan: The timespan of the rainstorm
		:return: A list of rain rates between each interval in mm
		"""
		rainData = np.random.gamma(1, intensity, int(timespan.total_seconds() / interval.total_seconds()))
		rainDataTotals = np.cumsum(rainData)
		time_start = time_start or now()
		rate = []
		for i in range(round(timespan.total_seconds() / interval.total_seconds())):
			timestamp = time_start + timedelta(seconds=i * interval.total_seconds())
			value = Millimeter(rainDataTotals[i])
			rate.append(TimeSeriesItem(value, timestamp))
		return rate


X_ = TypeVar('X_', int, float, np.ndarray)
Y_ = TypeVar('Y_', int, float, np.ndarray)
Array_ = TypeVar('Array_')
_PlotLabels = ForwardRef('PlotLabels')


# Section GraphItemData

@auto
class GraphItemData(Stateful, tag=...):
	_source: Plugin
	axisChanged: 'AxisSignal'

	lastUpdate: datetime

	_smooth: bool
	_figure: 'Figure'
	_interpolate: bool = True
	_interpolation_type: str = 'cubic'
	_smoothingType: str = 'savgol'
	_pathType: 'PathType'
	_graphic: Optional[QGraphicsItem]
	__normalX: np.array
	__normalY: np.array
	_key: CategoryItem
	_container: MultiSourceContainer
	__connectedContainer: Optional[Container]
	__connectedTimeseries: Optional[MeasurementTimeSeries]
	timeseries: MeasurementTimeSeries
	_labels: 'PlotLabels'
	_resolution: int = 5
	__connectedTimeseries: MeasurementTimeSeries | None

	__exclude__ = {'z'}

	log = log.getChild('GraphItemData')

	def __init__(self, parent: 'Figure' = None, **kwargs):
		self.pendingUpdate: Worker | None = None
		self._preferredSourceName = 'any'
		self.__pendingActions = []
		self._waitingForPreferredSourceTimeout = None
		self.__connectedTimeseries = None
		self.__connectedContainer = None
		super(GraphItemData, self).__init__()
		self._set_state_items_ = set()
		self.useTestData = kwargs.pop('useTestData', False)
		self.prep_init(stateful_parent=parent, relationship='child')
		self.__init_defaults__()
		self.add_defaults_to_state(kwargs)
		self.figure = parent
		self.state = kwargs
		parent.scene().view.loadingFinished.connect(self.waitForLoadComplete)
		parent.scene().view.resizeFinished.connect(self.onResizeDone)

	def __init_defaults__(self):
		self.__lastUpdate = None
		self.axisChanged = AxisSignal(self)
		self.uuid = uuid4()

		self.__normalX = None
		self.__normalY = None

	def __hash__(self):
		return hash(self.uuid)

	def __str__(self):
		return self.log_repr

	@cached_property
	def log_repr(self) -> str:
		try:
			return f'GraphItem({self.key.name})'
		except AttributeError:
			return f'GraphItem({self.uuid})'

	def __cancel_pending(self):
		if self.pendingUpdate is None:
			return
		try:
			self.pendingUpdate.cancel()
			del self.pendingUpdate
			self.pendingUpdate = None
			log.debug(f'{self.log_repr}: Has pending update with status {self.pendingUpdate.status}, cancelling')
		except AttributeError:
			pass

	@Slot()
	def onResizeDone(self):
		self.__clearCache()
		self.graphic.onResizeDone()

	# Section .events
	@Slot()
	def waitForLoadComplete(self):
		if not len(self.__pendingActions):
			return
		# Each action may queue itself again (`setContainer` does while the view is not Ready): run a copy, or the list grows as it is walked and the
		# load never ends (lev, 12-27: the GUI thread spent 8 minutes here after an item failed to load and the view never became Ready).
		actions, self.__pendingActions = list(self.__pendingActions), []
		for action in actions:
			action()
		if self.__pendingActions:
			return   # something queued itself again (not Ready yet): stay connected for the next `loadingFinished`
		try:
			self.figure.scene().view.loadingFinished.disconnect(self.waitForLoadComplete)
		except Exception:
			pass

	@Slot()
	def __onAxisTransform(self, axis: Axis):
		"""
		Called when given the signal that the parent figure's axis spread has changed
		either due to a graph zoom or figure margin change.

		Parameters
		----------
		axis: Axis
			The axis that has been transformed
		"""
		if not self.hasData:
			return
		self.graphic.onAxisTransform(axis)
		if self.labels.enabled:
			self.labels.onAxisTransform(axis)

	def connectTimeseries(self, container: Container):

		self.pendingUpdate = None
		try:
			disconnected = self.disconnectTimeseries()
		except ValueError:
			disconnected = True
		if not disconnected:
			raise ValueError('Failed to disconnect from existing timeseries')
		if (timeseries := container.timeseries) is None:
			# RemoteContainer (mode=remote) advertises timeseries-ness via its
			# wire flags, but the series itself doesn't cross the wire yet
			# (Phase 4.4). Stay empty exactly as if no source had data yet -
			# the documented behavior - instead of crashing on None.signals.
			log.info(f'GraphItem {self.key.name}: no timeseries data available yet (mode=remote: series do not cross the wire yet)')
			return False
		with timeseries.signals as signal:
			connected = signal.connectSlot(self.onValueChange)
			if connected:
				self.__connectedContainer = container
				self.__connectedTimeseries = container.timeseries
				if self.hasData:
					self.__clearCache()
					self.__onValueChange()
				log.verbose(f'GraphItem {self.key.name} connected to {self.__connectedTimeseries}', verbosity=1)
			else:
				log.warning(f'GraphItem {self.key.name} failed to connect to {container}')
		if connected:
			# The graph was built before the log was restored, so its series starts with the live readings only.
			# Seed it with what history holds, on the plugin's worker pool: the window keeps the last run's data
			# and a slow backend never holds up the paint. Idempotent and a no-op in mode=remote.
			backfill = getattr(container, 'backfillInBackground', None)
			if backfill is not None:
				backfill()
			self._ensureRemoteWindow(container)
		return connected

	def _ensureRemoteWindow(self, container: Container) -> None:
		"""Ask a remote container once more when the snapshot it handed us is shorter than the graph's window.

		A RemoteContainer starts its fetch window at the generic few hours; a series fetched for some other
		reader (or before the backend had loaded its forecast) can therefore be a handful of points in the
		middle of the graph. Connecting alone used that short snapshot indefinitely: a sibling plot a few
		hours long collapses the figure's shared time range and stretches every other line with it. Ask with
		this graph's own period; the response replaces the series in place and redraws all its plots.
		"""
		if not hasattr(container, '_tsPeriod') or not hasattr(container, 'prepare_for_ts_connection'):
			return
		frame = self.graph.timeframe
		needStart, needEnd = frame.historicalStart, frame.end + timedelta(hours=1)
		series = container.timeseries
		if series is not None and len(series):
			items = series.list
			slack = timedelta(minutes=5)
			if items[0].timestamp <= needStart + slack and items[-1].timestamp >= needEnd - slack:
				return
		log.info(f'{self.log_repr}: remote series does not cover {needStart:%m-%d %H:%M}..{needEnd:%m-%d %H:%M}; asking for the graph window')
		container.prepare_for_ts_connection(Request(self, lambda: None))

	def disconnectTimeseries(self) -> bool:
		if self.__connectedTimeseries is not None:
			disconnected = self.__connectedTimeseries.signals.disconnectSlot(self.onValueChange)
			if disconnected:
				log.debug(f'GraphItem {self.key.name} disconnected from {self.__connectedTimeseries}')
				self.__connectedTimeseries = None
				self.__connectedContainer = None
				self.__clearAxis(Axis.Both, rebuild=False)
				self.__clearCache()
			else:
				log.warning(f'GraphItem {self.key.name} failed to disconnect from {self.__connectedTimeseries}')
			return disconnected
		raise ValueError('No timeseries connected')

	@Slot()
	def onValueChange(self):
		"""
		Called when the value of the timeseries has changed.  Alerts parent figure
		that its values have changed.  The figure briefly waits for other GraphItemData to
		announce their own changes before announcing that the transform needs to be updated.

		Note: This slot should not update the transform, it should wait for the parent figure
		to finish collecting announcements from sibling GraphItemData.
		"""
		if not self.hasData:
			return
		return self.__onValueChange()

	def __onValueChange(self):
		# connectTimeseries runs on a worker thread (setContainer), and the axis,
		# graphic and label updates below add and remove scene items.
		if not isMainThread():
			callOnMainThread(self.__onValueChange)
			return
		if self.graph.scene() is None:
			return  # the board was rebuilt (the night theme) after this was queued: the graph is gone
		self.log.debug(f'Updating GraphItemData\[{self.key.name}]... Reason: value change')
		self.graph.onAxisChange(Axis.Both)
		self.__clearAxis(Axis.Both)
		self.graphic.onDataChange()
		if self.labels.enabled:
			self.labels.onDataChange(Axis.Both)

		self.__lastUpdate = now()

		# not instant: let AxisSignal's timer coalesce multi-source update storms
		self.axisChanged.announce(Axis.Both)

	@Slot(MultiSourceContainer)
	def listenForKey(self, container: MultiSourceContainer):
		self.container = container
		LevityDashboard.get_channel(self.key).disconnectSlot(self.listenForKey)

	def __clearAxis(self, axis: Axis, rebuild: bool = True):
		# TODO: Add a check to see if the axis value actually changed and only announce if it did
		"""Called by only when the value of the timeseries has changed."""
		self.__clearCache()
		if len(self.list) < 5:
			return
		if axis & Axis.X:
			self.__normalX = None
		if axis & Axis.Y:
			self.__normalY = None
		if rebuild:
			self.normalizeData()

	def __clearCache(self):
		clearCacheAttr(self, 'data', 'list', 'smoothed', 'dataTransform')

	def refresh(self):
		if self.computedSeries is not None:
			# Nothing pushes these values: the window has moved, so sample it again.
			self.__clearCache()
			self.__clearAxis(Axis.Both)
			self.graphic.onDataChange()
			return
		if self.container is None:
			return
		if not self.hasData:
			if self.container.getTimeseries(self.key) is not None:
				self.setContainer('refresh')
			return
		log.debug(f'refreshing {self.key}')
		self.timeseries.refresh()
		self.__clearCache()
		self.__clearAxis(Axis.Both)
		self.graphic.onDataChange()
		if self.labels.enabled:
			# onDataChange, not refresh: only the former calls resetAxis, which
			# invalidates the labels' cached normalised x/y. refresh() alone
			# recomputes each label's *text* and then places it with
			# first-generation coordinates, so the plot moved and its labels
			# stayed put - and pressing the refresh key made no difference,
			# because this is the path the refresh key takes.
			self.labels.onDataChange(Axis.Both)
		self.log.info(f'GraphItemData[{self.key.name}] refreshed')

	@property
	def figure(self) -> 'Figure':
		return self._figure

	@figure.setter
	def figure(self, figure: 'Figure'):
		# if item is already assigned to a figure, disconnect the signals and
		# remove the item from the figure's list of items
		if existingFigure := getattr(self, '_figure', None):
			existingFigure.axisChanged.disconnectSlot(self.__onAxisTransform)
			self.axisChanged.disconnectSlot(existingFigure.onGraphItemUpdate)
			existingFigure.removeItem(self)

		self._figure = figure
		# Parenthesised: without them the walrus captures the *comparison*, so
		# `graphic` was a bool and the reparent silently never happened (and
		# would have raised on True.setParentItem if it ever were reached).
		if (graphic := getattr(self, '_graphic', None)) is not None:
			graphic.setParentItem(figure)

		# Connect slot that informs the figure to update the transform
		self.axisChanged.connectSlot(self._figure.onGraphItemUpdate)

		# Connect figures signals to update the local transform
		self._figure.axisTransformed.connectSlot(self.__onAxisTransform)

	@property
	def graph(self) -> 'GraphPanel':
		return self._figure.graph

	# Section .properties

	@StateProperty(dependencies={'plot'})
	def z(self) -> int:
		return self.graphic.zValue()

	@z.setter
	def z(self, z: int):
		self.graphic.setZValue(z)

	@z.encode
	def z(z: float) -> int:
		return round(z)

	@z.condition
	def z(self) -> bool:
		return len(self.figure.plotData) > 1

	@StateProperty(key='plot')
	def graphic(self) -> 'Plot':
		return self._graphic

	@graphic.setter
	def graphic(self, value):
		self._graphic = value
		if figure := getattr(self, '_figure', None):
			self._graphic.setParentItem(figure)

	@graphic.factory
	def graphic(self) -> 'Plot':
		# The dashboard's whole state is stashed on the owner before its children are built, so the plot
		# class can follow `plot: {type: bar}` from the start rather than swapping afterwards.
		raw = getattr(self, '_rawItemState', None)
		plotState = raw.get('plot') if isinstance(raw, dict) else None
		self._graphic = graphic = plotClassFor(plotState)(self)
		return graphic

	@graphic.update
	def graphic(self, value: dict):
		cls = plotClassFor(value)
		if type(self._graphic) is not cls:
			self.__swapGraphic(cls)
		self._graphic.state = value

	def __swapGraphic(self, cls: Type['Plot']):
		"""Replace the plot with one of another class: a reload that changed `type`."""
		old = self._graphic
		with suppress(RuntimeError, TypeError):
			self._figure.signals.clicked.disconnect(old.showToolTip)
		itemLifetime.dispose(old)
		self._graphic = cls(self)
		self._graphic.setParentItem(self._figure)
		clearCacheAttr(self, 'data', 'dataTransform')

	@StateProperty(sortOrder=2, default=Stateful, dependencies={'key'}, allowNone=False)
	def labels(self) -> 'PlotLabels':
		return self._labels

	@labels.setter
	def labels(self, value: 'PlotLabels'):
		self._labels = value

	@labels.decode
	def labels(state: bool) -> dict:
		if isinstance(state, bool):
			return {'enabled': state}
		if not isinstance(state, dict):
			raise ValueError(f'Invalid state for PlotLabels: {state}')
		return state

	@labels.factory
	def labels(self) -> 'PlotLabels':
		return PlotLabels(source=self, surface=Surface(parent=self.figure))

	@labels.after
	def labels(self):
		labels = self.labels
		if labels.enabled:
			if labels.surface.parentItem() is None:
				labels.surface.setParentItem(self.figure)
		else:
			itemLifetime.dispose(labels.surface)

	@StateProperty(default=True, allowNone=False, after=refresh)
	def interpolate(self) -> bool:
		return getattr(self, '_interpolate', True)

	@interpolate.setter
	def interpolate(self, value):
		self._interpolate = value

	@StateProperty(default=True, allowNone=False, after=refresh)
	def smooth(self) -> bool:
		return getattr(self, '_smooth', True)

	@smooth.setter
	def smooth(self, value):
		self._smooth = value

	@StateProperty(default=1.0, allowNone=False, after=refresh)
	def smoothingStrength(self) -> float:
		return getattr(self, '_smoothingStrength', 1.0)

	@smoothingStrength.setter
	def smoothingStrength(self, value: float | int):
		self._smoothingStrength = value

	@smoothingStrength.condition
	def smoothingStrength(self):
		return self.smooth

	@StateProperty(key='smooth-ype', default='savgol', after=refresh)
	def smoothingType(self) -> str:
		return self._smoothingType

	@smoothingType.setter
	def smoothingType(self, value: str):
		self._smoothingType = value

	@smoothingType.decode
	def smoothingType(value: str) -> str:
		folded = value.casefold()
		if value not in SMOOTH_TYPES:
			folded = next(iter(get_close_matches(folded, SMOOTH_TYPES, n=1, cutoff=0.8)) or 'savgol')
		return folded

	@StateProperty(key='interpolate', default=True, after=refresh)
	def interpolate(self) -> bool:
		return self._interpolate

	@interpolate.setter
	def interpolate(self, value: bool):
		self._interpolate = value

	@StateProperty(key='interpolation-type', default='cubic', after=refresh)
	def interpolationType(self) -> str:
		return self._interpolation_type

	@interpolationType.setter
	def interpolationType(self, value: str):
		self._interpolation_type = value

	@interpolationType.decode
	def interpolationType(value: str) -> str:
		folded = value.casefold()
		if value not in str:
			folded = next(iter(get_close_matches(folded, str, n=1, cutoff=0.8)) or 'cubic')
		return folded

	@StateProperty(exclude=True, dependencies={'labeled', 'interpolate', 'smooth', 'smoothingStrength', 'source'})
	def key(self) -> CategoryItem:
		return self._key

	@key.setter
	def key(self, value):
		clearCacheAttr(self, 'log_repr')
		if isinstance(value, str):
			value = CategoryItem(value)
		if getattr(self, '_key', Unset) == value:
			return
		self._key = value

	@key.after
	def key(self):
		self.container = LevityDashboard.get_container(self._key, None)

	@StateProperty(default=AnySource, dependencies={'labeled', 'interpolate', 'smooth', 'smoothingStrength'})
	def source(self) -> Plugin | SomePlugin:
		return getattr(self, '_source', AnySource)

	@source.setter
	def source(self, value: Plugin):
		self._source = value or AnySource

	@source.after
	@thread_safe
	def source(self):
		if getattr(self, '_container', None):
			self.setContainer('Source Change Menu')

	@source.encode
	def source(value: Plugin) -> str:
		return getattr(value, 'name', 'any')

	@source.decode
	def source(self, value: str) -> Plugin:
		source = LevityDashboard.plugins.get(value, AnySource)
		self._preferredSourceName = value
		if source is None:
			log.info(f'{value} is not a valid source or the plugin is not Loaded')
		return source

	@property
	def currentSource(self) -> Plugin | None:
		return getattr(self.__connectedContainer, 'source', None)

	def changeSource(self, source: Plugin):
		if self.currentSource is source:
			return
		self.source = source

	@property
	def connectedContainer(self) -> Container | None:
		return self.__connectedContainer

	@property
	def timeseries(self) -> MeasurementTimeSeries | None:
		return self.__connectedTimeseries

	@property
	def container(self) -> MultiSourceContainer | None:
		return getattr(self, '_container', None)

	@container.setter
	def container(self, container: MultiSourceContainer):
		# TODO: Rename this property to 'container' and add a new property 'timeseries'
		# TODO: Figure out why windSpeed is not being set

		if self.computedSeries is not None:
			# A computed series has no container to find: it is sampled when it is drawn.
			return
		if container is None:
			LevityDashboard.dispatcher.notifyWhenKeyAdded(self.key, self.setContainer)
			return
		if self.container is container:
			return
		self._container = container

		if self._waitingForPreferredSourceTimeout is not None:
			self._waitingForPreferredSourceTimeout.cancel()

		self.setContainer()

	__rankedFetchPending = False

	def _rankedFetched(self) -> None:
		self.__rankedFetchPending = False
		self.reconsiderSource()

	def reconsiderSource(self, reason=None) -> None:
		"""A graph that takes any source connected to whichever answered first; once the ranked one has its series, move over to it.
		(lev 12-24: PirateWeather answered 0.15 s before OpenMeteo, so after some starts the rain plot drew 7 days of PirateWeather
		and after others 16 days of OpenMeteo.)"""
		try:
			if self.source is not AnySource or self.container is None or self.__connectedContainer is None:
				if reason:
					log.debug(
						f'GraphItem {self.key.name} re-check after {reason}: stays, source={self.source!r} '
						f'container={self.container is not None} connected={self.__connectedContainer is not None}'
					)
				return
			ranked = self.container.getTimeseries(AnySource, strict=True, fetched=False)
			if ranked is not None and ranked is not self.__connectedContainer and ranked.timeseries is None:
				# mode=remote: the ranked source's series is not here yet. Ask for it, and look again once it is.
				if not self.__rankedFetchPending:
					self.__rankedFetchPending = True
					log.warning(f'GraphItem {self.key.name}: asking {ranked!r} for its series, it ranks above {self.__connectedContainer!r}')
					ranked.prepare_for_ts_connection(Request(self, self._rankedFetched))
				return
			if reason:
				log.debug(
					f'GraphItem {self.key.name} re-check after {reason}: connected to {self.__connectedContainer!r}, ranked is {ranked!r}'
					f'{" (same)" if ranked is self.__connectedContainer else ""}'
				)
			if ranked is not None and ranked is not self.__connectedContainer:
				log.warning(f'GraphItem {self.key.name}: moving from {self.__connectedContainer!r} to the ranked source {ranked!r}')
				self.connectTimeseries(ranked)
		except Exception:
			log.warning(f'GraphItem {self.key.name}: could not move to the ranked source', exc_info=True)

	def setContainer(self, trigger=None) -> None:
		if self.figure.scene().view.status != 'Ready':
			self.__pendingActions.append(partial(self.setContainer, 'pendingActions'))
			return

		multiSourceContainer = self.container or LevityDashboard.get_container(self.key, None)
		if multiSourceContainer is None:
			LevityDashboard.dispatcher.notifyWhenKeyAdded(self.key, partial(self.setContainer, 'notifyWhenAdded'))
			return

		correctSource = False
		timeSeriesContainer = multiSourceContainer.getTimeseries(self.source, strict=True)

		if timeSeriesContainer is None:
			multiSourceContainer.getPreferredSourceContainer(self, self.source, partial(self.setContainer, 'getPreferredSourceContainer'), timeseriesOnly=True)
		elif timeSeriesContainer.source is self.source or self.source is AnySource:
			correctSource = True

		if correctSource:
			try:
				self._waitingForPreferredSourceTimeout.cancel()
			except AttributeError:
				pass
			self._waitingForPreferredSourceTimeout = None

			self.connectTimeseries(timeSeriesContainer)
			if self.source is AnySource:
				multiSourceContainer.onRankChange(self.reconsiderSource)

			return
		elif timeSeriesContainer is not None:
			multiSourceContainer.getPreferredSourceContainer(self, self.source, partial(self.setContainer, 'getPreferredSourceContainer'), timeseriesOnly=True)

		if self._waitingForPreferredSourceTimeout is None:
			def giveupAsync():
				log.debug(f'Giving up waiting for preferred source {self.source.name}[{self.key}]')
				fallbackContainer = multiSourceContainer.getTimeseries(self.source, strict=True)
				if fallbackContainer is None:
					log.debug(
						f'No fallback container found for {self.source.name}[{self.key}]. '
						f' Waiting for any timeseries source to become available.'
					)
					multiSourceContainer.getPreferredSourceContainer(self, AnySource, giveupAsync(), timeseriesOnly=True)
					return
				log.debug(f'Using {fallbackContainer!r} instead.')
				self.connectTimeseries(fallbackContainer)


	@StateProperty(key='series', default=None, allowNone=True)
	def computedSeries(self) -> Optional[str]:
		"""A computed series drawn in place of a key: `series: sun-altitude` or `moon-altitude`.

		The plot needs no container and no history: the series is sampled across the graph's own window
		when it is drawn (`lib/altitudes.py`), from the configured place. `key` still names the plot.
		"""
		return getattr(self, '_computedSeries', None)

	@computedSeries.setter
	def computedSeries(self, value):
		self._computedSeries = None if value in (None, False, '') else str(value)

	@StateProperty(default=5, allowNone=False, after=refresh)
	def resolution(self) -> int:
		"""The number of points per pixel to use when drawing the graph."""
		return self._resolution

	@resolution.setter
	def resolution(self, value: int):
		self._resolution = value

	@property
	def hasDataAvalible(self) -> bool:
		try:
			return self.__connectedContainer.isTimeseries
		except Exception:
			return False

	@property
	def hasData(self):
		if self.computedSeries is not None:
			return bool(len(self.list))
		if self.__connectedContainer is None:
			return False
		try:
			return self.__connectedContainer.isTimeseries and len(self.list)
		except Exception as e:
			return False

	def __rich_repr__(self):
		if key := getattr(self, '_key', None):
			yield 'key', key
		lastUpdate = self.lastUpdate
		if lastUpdate is not None:
			updated = (now() - self.lastUpdate).total_seconds()
			if updated < 1:
				yield 'updated', 'just now'
			else:
				relativeTime = Time.Second(updated).auto
				timeValue: int = round(relativeTime)
				timeAgo = f'{timeValue} {type(relativeTime).pluralName.lower() if timeValue != 1 else type(relativeTime).name.lower()} ago'
				yield 'lastUpdate', timeAgo
		else:
			yield 'lastUpdate', 'never'
		if (value := self.timeseries) is not None:
			yield 'plot', self.graphic
			yield 'length', len(value)
			yield 'timeframe', self.timeframe
			yield 'min', min(value)
			yield 'max', max(value)
			yield 'dataType', self.dataType

			if self.currentSource is not None and self.source:
				yield 'source', f'✓ {self.source.name}', self.source
			else:
				yield 'source', value.source.name, self.source

			labels = self.labels
			yield 'labeled', labels.enabled
			if labels.enabled:
				yield 'labels', labels

			interpolate = self.interpolate
			yield 'interpolated', interpolate
			if interpolate:
				yield 'resolution', self.resolution

			smooth = self.smooth
			yield 'smoothed', smooth
			if smooth:
				yield 'smoothingStrength', self.smoothingStrength
		else:
			yield 'uninitialized', True

	# Section .data

	@property
	def lastUpdate(self) -> datetime | None:
		return self.__lastUpdate

	@cached_property
	def dataTransform(self) -> QTransform:
		t = QTransform()
		graphTimeRange = self.figure.graph.timeframe.rangeSeconds
		if self.hasData:
			T = (self.data[1] - self.figure.dataValueRange.min) / self.figure.dataValueRange.range
			t.translate(0, T.min())
			# `normalize` puts x over the figure's shared span (`figureTimeRangeMaxMin`), not this plot's own
			# span. Scaling by the plot's own range here only cancels that denominator when every plot covers
			# the same times. A shorter sibling (a series that has only a few hours yet) made the long ones
			# stretch many times too wide, so a temperature line showed a handful of morning hours as a flat
			# line and ended where its clipped pixmap did - halfway across the graph.
			t.scale((self.figure.figureTimeRangeMaxMin.total_seconds() / graphTimeRange), np.ptp(T))
		return t

	def __updateTransform(self, axis: Axis):
		xTranslate, yTranslate = None, None
		xScale, yScale = None, None
		if axis & Axis.X:
			xTranslate = (self.timeframe.min.timestamp() - self.figure.figureMinStart.timestamp()) / self.figure.graph.timeframe.seconds
		if axis & Axis.Y:
			T = (self.data[1] - self.figure.dataValueRange.min) / self.figure.dataValueRange.range
			yTranslate = T.min()
			yScale = np.ptp(T)
		modifyTransformValues(self.dataTransform, xTranslate, yTranslate, xScale, yScale)

	@property
	def combinedTransform(self):
		return self.dataTransform * self.figure.figureTransform

	@property
	def visibleOnlyTransform(self):
		timeOffset = (self.timeframe.min - self.figure.graph.timeframe.start).total_seconds() / self.figure.graph.timeframe.seconds
		t = QTransform()
		if self.plotValues:
			start = (self.figure.graph.timeframe.start - self.figure.graph.timeframe.offset).timestamp()
			end = start + self.figure.graph.timeframe.timeframe.total_seconds()
			a = [i for i, j in enumerate(self.data[0]) if start <= j <= end]
			i = min(a)
			j = max(a)
			minMax = self.figure.dataValueRange[i:j]
			T = (self.data[1][i:j] - minMax.min) / minMax.range * (self.figure.dataValueRange.range / minMax.range)
			t.translate(-timeOffset, T.min())
			t.scale(1, np.ptp(T))
		return t

	@cached_property
	def timeframe(self) -> DataTimeRange:
		return DataTimeRange(self)

	def refreshPeaksAndTroughs(self, callback: Callable[[], Tuple[list, list]]):
		UILogger.verbose(f'GraphItem({self.key.name}): Calculating peaks and troughs')
		# Two turns merge into one label only when they are close: a flat bottom, or twin dips of the same night.
		# `hours / 5` was 14 h on a three-day graph, so it merged a turn with another one a half-day away and
		# placed the label halfway between them.
		h = min(1.5, self.graph.timeframe.hours / 5)
		result = findPeaksAndTroughs(self.smoothed, spread=timedelta(hours=9), groupingSize=timedelta(hours=h))
		callback(result)

	@staticmethod
	def __parseData(
		values: Optional[Iterable[TimeAwareValue] | Tuple[X_, Y_]] = None,
		value: Optional[TimeAwareValue | Tuple[X_, Y_]] = None,
		x: Optional[Iterable[X_]] = None,
		y: Optional[Iterable[Y_]] = None,
		axis: Optional[Axis] = None,
	) -> Tuple[X_ | None, Y_ | None]:
		axis = axis or Axis.Both

		if values is not None:
			values = list(values)
			if not values:
				empty = np.empty(0, dtype='f4')
				return (empty if axis.X & Axis.X else None), (empty if axis.Y & Axis.Y else None)
			if any(isinstance(i, TimeAwareValue) for i in values):
				x = {'iter': (int(i.timestamp.timestamp()) for i in values), 'dtype': 'i4'}
				y = {'iter': (float(i.value) for i in values), 'dtype': 'f4'}
			elif any(isinstance(i, tuple) for i in values):
				x = {'iter': (int(i[0]) for i in values), 'dtype': 'i4'}
				y = {'iter': (float(i[1]) for i in values), 'dtype': 'f4'}
			x = np.fromiter(**x) if axis.X & Axis.X else None
			y = np.fromiter(**y) if axis.Y & Axis.Y else None
			return x, y
		elif x is not None and y is not None:
			pass
		elif x is not None:
			x, y = x, None
		elif y is not None:
			x, y = None, y
		elif value is not None:
			if isinstance(value, TimeAwareValue):
				x, y = value.timestamp, value.value
			elif isinstance(value, tuple):
				x, y = value

		if axis == Axis.Both:
			return x, y
		elif axis == Axis.X:
			return x, None
		elif axis == Axis.Y:
			return None, y
		raise ValueError('Invalid axis or data')

	def normalize(self, **data) -> Union[QPointF, list[QPointF]]:
		"""
		:param axis: Vertical or Horizontal
		:return: tuple of normalized points (_values between 0 and 1)
		"""
		x, y = self.__parseData(**data)
		if (x is not None and not len(x)) or (y is not None and not len(y)):
			return [0], [0]

		if y is not None:
			# Against the whole series, whatever part of it was asked for: `dataTransform` maps that range. The peak
			# and trough labels used to be scaled to their own range, which put a lone 62 degree dip at the
			# bottom of the graph when the line went on down to 38.
			whole = self.data[1]
			whole = y if whole is None or not len(whole) else np.asarray(whole)
			y = (y - whole.min()) / (np.ptp(whole) or 1)
		if x is not None:
			start = self.graph.timeframe.start
			seconds = self.figure.figureTimeRangeMaxMin.total_seconds()
			if seconds > 0:
				x = (x - start.timestamp()) / seconds
			else:
				# One sample, a stalled source or a frozen clock: no time span to scale by.
				# Pin every point to the left edge, as a flat series is pinned to the bottom.
				x = np.zeros_like(x, dtype=float)
		return x, y

	def normalizeToFrame(self, **data):
		x, y = self.__parseData(**data)

		margins = self.figure.marginRect
		margins.setWidth(self.figure.geometry.absoluteWidth)

		if y is not None:
			y = y * margins.height() + margins.top()
		if x is not None:
			x = x * margins.width() + margins.left()
		return x, y

	def normalizeData(self):
		x, y = None, None
		values = {'axis': Axis.Neither}
		if self.__normalX is None:
			values['axis'] |= Axis.X
			values['x'] = self.data[0]
		if self.__normalY is None:
			values['axis'] |= Axis.Y
			values['y'] = self.data[1]
		if values['axis']:
			x, y = self.normalize(**values)
		if x is not None:
			self.__normalX = x
		if y is not None:
			self.__normalY = y

	@property
	def plotValues(self) -> [QPointF]:
		return [QPointF(ix, iy) for ix, iy in zip(self.normalizedX, self.normalizedY)]

	@property
	def normalizedX(self):
		if self.__normalX is None:
			self.normalizeData()
		return self.__normalX

	@property
	def normalizedY(self):
		if self.__normalY is None:
			self.normalizeData()
		return self.__normalY

	@property
	def timeArray(self) -> np.array:
		return self.data[0]

	@cached_property
	def smoothed(self) -> np.array:
		"""Reduced and smoothed data set of the graph item"""

		from scipy.interpolate import interp1d

		tz = LOCAL_TIMEZONE
		dataType = self.dataType
		x, y = self.data

		newPeriod = int(round(self.graph.secondsPerPixel * self.resolution))
		s = round((x[-1] - x[0]) / newPeriod / 5)

		xS = np.linspace(x[0], x[-1], s)
		y, x = interp1d(x, y)(xS), xS

		return [TimeSeriesItem(dataType(y), timestampToTimezone(x, tz=tz)) for x, y in zip(x, y)]

	@property
	def wireTimeseriesPeriod(self) -> tuple[timedelta, timedelta]:
		"""Duck-typed contract read by RemoteContainer.prepare_for_ts_connection
		(lib/wire/containers.py) via getattr(request.requester, 'wireTimeseriesPeriod',
		None) - lets a mode=remote wire fetch match this panel's actual configured
		timeframe instead of a generic default. Returns the same (min, max) bounds
		`.list` below already uses to slice locally-available data
		(historicalStart = now + lookback, end = now + range), just as timedeltas
		relative to now rather than absolute datetimes - the wire request is built
		from a period, not a point in time (see messages.build_ts_request).

		Deliberately fetches WIDER than the visible timeframe. The timeframe is
		a display window, not a data limit - the graph scrolls, so bounding the
		request to it left nothing to scroll into and made mode=remote show less
		data than mode=live for the same dashboard. The floors below cover any
		builtin plugin's horizon (OpenMeteo tops out at 16 forecast days), and
		the payload is columnar and hourly, so over-fetching costs a few hundred
		points. Panning beyond even this still has no re-fetch - see
		docs/tasks/timeseries-viewport-and-control-plane.md."""
		frame = self.graph.timeframe
		return min(frame.lookback, _WIRE_FETCH_LOOKBACK), max(frame.range, _WIRE_FETCH_HORIZON)

	def sideSeries(self, key) -> tuple[np.ndarray, list] | None:
		"""Another key's samples over this plot's window: epoch seconds and the values as the source holds them.

		`key` may be an expression: a computed key holds one value and no history, so the
		expression is evaluated at each sample time of the keys it reads (`derive`) instead.

		None when the key is unknown, has no timeseries yet, or has nothing in the window.
		"""
		text = str(key)
		try:
			expression = Expression.parse(text)
		except ExpressionError:
			expression = None
		if expression is None or expression.plainKey is not None:
			items = self._sideItems(key)
			if items is None:
				return None
			return np.array([i.timestamp.timestamp() for i in items]), [i.value for i in items]
		inputs = {}
		for inputKey in expression.inputKeys:
			if (items := self._sideItems(inputKey)) is None:
				return None
			inputs[inputKey] = Series([i.timestamp for i in items], [number(i.value) for i in items], raw=[i.value for i in items])
		try:
			derived = derive(expression, inputs, now())
		except ExpressionError as e:
			log.warning(f'{text!r}: {e}; it draws without it')
			return None
		if not len(derived):
			return None
		return np.array([t.timestamp() for t in derived.times]), derived.raw

	def _sideItems(self, key) -> list | None:
		"""The samples of one plain key inside this plot's window, or None."""
		container = LevityDashboard.get_container(CategoryItem(str(key)), None)
		series = container.getTimeseries(AnySource) if container is not None else None
		if series is None or series.timeseries is None:
			return None
		end = self.graph.timeframe.end + timedelta(hours=1) if not self.graph.scrollable else None
		items = series.timeseries[self.graph.timeframe.historicalStart:end]
		return list(items) if len(items) else None

	@cached_property
	def list(self):
		if (series := self.computedSeries) is not None:
			return self._computedList(series)
		if self.useTestData:
			return TestData.generate_random_rainstorm_rate()
		end = self.graph.timeframe.end + timedelta(hours=1) if not self.graph.scrollable else None
		if self.hasDataAvalible and len(sliced := self.timeseries[self.graph.timeframe.historicalStart:end]):
			return sliced
		return []

	#: How many points a computed series is sampled to across its window. One per ~3 px of a wide graph.
	SERIES_SAMPLES = 96

	def _computedList(self, series: str) -> list:
		"""Sample a computed series (the sun's or moon's height) across the graph's own window."""
		frame = self.graph.timeframe
		start, end = frame.historicalStart, frame.end
		span = max((end - start).total_seconds(), 60)
		step = timedelta(seconds=max(span / self.SERIES_SAMPLES, 60))
		try:
			from LevityDash.lib.altitudes import altitudeSeries
			from LevityDash.lib.config import userConfig
			lat, lon = float(userConfig.lat), float(userConfig.lon)
			samples = altitudeSeries(series, start, end, step, lat, lon)
		except Exception as e:
			log.warning(f'{self.log_repr}: no {series} to draw: {e}')
			return []
		return [TimeSeriesItem(value, timestamp) for timestamp, value in samples]

	@cached_property
	def data(self) -> np.array:
		# TODO: Add try/except for when the data is not sorted
		arr = np.array([(i.timestamp.timestamp(), float(i.value)) for i in self.list])

		# remove duplicates x values
		arr = _uniqueByTime(arr)
		x, y = arr.T

		if len(x) == 1:
			return x, y

		resolution = self.resolution

		# Resample

		# Bars sit on the source's own samples: resampling would turn one hour into dozens of slivers.
		raw = getattr(getattr(self, '_graphic', None), 'wantsRawData', False)

		newPeriod = int(round(self.graph.secondsPerPixel * resolution))

		# A source far denser than the plot (a 3-second station on a day-wide graph) is not resampled:
		# interpolating one point per 5 pixels and smoothing it draws the average, which flattens gusts
		# and spikes into a straight line. Keep each drawing point's extremes instead (see `_envelope`).
		drawingPoints = max(int((x[-1] - x[0]) / max(newPeriod, 1)), 1)
		dense = len(x) >= DENSE_SAMPLES_PER_POINT * drawingPoints
		if dense and not raw:
			x, y = envelope(x, y, newPeriod)

		if self.interpolate and len(x) > 5 and not raw and not dense:
			from scipy.interpolate import CubicSpline, interp1d, UnivariateSpline

			# create new period for the given resolution

			x_interp = np.arange(arr[0][0], arr[-1][0], newPeriod)
			interp_type = self._interpolation_type

			match interp_type:
				case 'linear':
					interpField = interp1d(x, y)
				case 'cubic':
					interpField = CubicSpline(x, y)
				case 'spline':
					interpField = UnivariateSpline(x, y)
				case _:
					raise ValueError(f'Invalid smoothing type: {self.smoothingType}')
			x = x_interp
			y = interpField(x_interp)

		# Smooth. Not an envelope: smoothing its peaks down is exactly what it exists to prevent.
		if self.smooth and len(x) > 5 and not raw and not dense:
			smooth_type = self.smoothingType
			strength = self.smoothingStrength
			scene = self.graph.scene()    # None for a graph the night theme's rebuild has just taken off
			dpi = getDPI(scene.view.screen() if scene is not None else None)

			sf = max(int(round(dpi / (resolution * strength * _GOLDEN))), 1)
			# savgol_filter requires an odd window_length <= len(y) and >
			# polyorder (2 here); sf is sized assuming a live-mode-length
			# series, but a short window (a sparse remote fetch, or any
			# thinly-populated series) can have far fewer points than that -
			# clamp rather than crash the render. Below the polyorder floor,
			# there's nothing meaningful to smooth, so skip it entirely.
			sf = min(sf, len(y) if len(y) % 2 == 1 else len(y) - 1)

			if sf > 2:
				match smooth_type:
					case 'savgol':
						from scipy.signal import savgol_filter
						yy = savgol_filter(y, sf, 2)
					case None | 'gaussian' | 'convolve':
						padding = int((sf - 1) / 2)
						y = np.pad(y, (padding, padding), 'wrap')
						kernel = gaussianKernel(sf, sf * 2)
						yy = np.convolve(y, kernel, mode='valid')
						clipX = int((len(y) - len(yy)) / 2)
						x = x[clipX:-clipX]
					case _:
						raise ValueError(f'Invalid smoothing type: {smooth_type}')

				y = yy.round(6)

		# Clip values
		if (limits := getattr(self.dataType, 'limits', None)) is not None:
			y = np.clip(y, *limits)

		return x, y

	@property
	def dataType(self) -> Type[Measurement] | Type[float] | None:
		if self.computedSeries is not None:
			return float
		return type(self.timeseries.first.value) if self.hasData else None

	def pos_px_to_value(self, x: QPoint | QPointF | int | float | datetime | timedelta) -> TimeSeriesItem | None:
		if not self.hasData:
			return None

		time_from_now: timedelta

		if isinstance(x, timedelta):
			time_from_now = x
		elif isinstance(x, datetime):
			time_from_now = x - now()
		elif isinstance(x, (int, float)):
			time_from_now = timedelta(seconds=x * self.graph.secondsPerPixel)
		elif isinstance(x, (QPoint, QPointF)):
			time_from_now = timedelta(seconds=x.x() * self.graph.secondsPerPixel)
		else:
			raise ValueError(f'Invalid type for x: {type(x)}')

		min_from_now = now() - self.timeframe.min

		time_from_now += min_from_now


		l = self.smoothed
		span = self.timeframe.range
		# One sample, a stalled source or a frozen clock: no span to index by.
		# There is a single sample to land on, so take it rather than divide by zero.
		index = round(time_from_now / span * len(l)) if span else 0
		i = sorted((0, index, len(l) - 1))[1]
		return l[i]

class PathType(Enum):
	Linear = 0
	Cubic = 2
	Quadratic = 3
	Spline = 4


class PlotTip(QToolTip):


	def __init__(self, parent):
		super().__init__(parent)

	@staticmethod
	def hideText() -> None:
		return


Effect = TypeVar('Effect', bound=QGraphicsEffect)


#: The shadows on a graph: how far one falls and how soft it is, as shares of the mark that throws it, and how dark. A mark's
#: own size, never the plot's: a share of the plot's height threw each line and icon a dark copy far below itself. Only the
#: marks throw one: a fill or a glow is light on the sky, and shading it darkened everything under the curve.
LINE_SHADOW = (0.25, 0.25, 0.35)
MARK_SHADOW = (0.05, 0.07, 0.35)
BAR_SHADOW = (0.12, 0.12, 0.35)
#: The value labels' shadow: the one the board's other numbers have.
LABEL_SHADOW = {'style': 'shadow', 'depth': 0.05, 'softness': 0.07, 'strength': 0.22}


_shadow_renderer_scene: Optional['RendererScene'] = None


def _get_shadow_renderer_scene() -> 'RendererScene':
	# Shared across all Plot instances - bakeEffects always runs on the GUI
	# thread (Worker on_result), sequentially, so reuse avoids constructing a
	# fresh QGraphicsScene for every shadow bake.
	global _shadow_renderer_scene
	if _shadow_renderer_scene is None:
		_shadow_renderer_scene = RendererScene()
	return _shadow_renderer_scene


def _strokeOutline(path: QPainterPath, pen: QPen) -> QPainterPath:
	"""What ``pen`` paints along ``path``, dashes and all, as a shape that can throw a shadow."""
	outline = QPainterPathStroker(pen).createStroke(path)
	outline.setFillRule(Qt.FillRule.WindingFill)
	return outline


# Section Plot
@auto
@DebugPaint
class Plot(GlowMixin, QGraphicsPixmapItem, Stateful):
	""" The graphical plot of GraphItemData.
	All updates are handled by the GraphItemData.
	"""
	_shape: QPainterPath
	_shape_normal: QPainterPath
	#: A cascade layer's offset up the plot, as a share of its height (see `cascade`); None is a plain line.
	_cascadeOffset: Optional[float] = None

	_dashPattern: list[int]
	_type: PathType
	figure: 'Figure'
	data: GraphItemData
	_style: Qt.PenStyle
	_weight: float
	pathType: PathType
	_temperatureGradient: Optional[Gradient] = None
	__path: QPainterPath
	effects: Dict[str, Dict[str, Effect | Any]]

	if TYPE_CHECKING:
		def scene(self) -> LevityScene: ...

	def __init__(self, parent: GraphItemData, **kwargs):
		self._shape = QPainterPath()
		self._shape_normal = QPainterPath()
		self._pathDirty = False
		self.__dataTransformAtRender = QTransform()
		self.__path = QPainterPath()
		self._shape = QPainterPath()
		self.__pen = QPen()
		self._set_state_items_ = set()
		self._gradientValue = None
		self.data: GraphItemData = parent
		self.figure: 'Figure' = parent.figure
		self.effects = {}
		super().__init__()
		self.setParentItem(parent.figure)
		self.render_delay = QTimer(singleShot=True, timeout=self.render, interval=333)
		self._normalPath = QPainterPath()

		self.prep_init(stateful_parent=parent.figure, relationship='child')
		self.state = self.add_defaults_to_state(kwargs)
		self.setAcceptHoverEvents(True)
		self.setParentItem(self.figure)
		self.setFlag(QGraphicsItem.ItemIsMovable, False)
		self.setFlag(QGraphicsItem.ItemClipsToShape, False)
		self.figure.signals.clicked.connect(self.showToolTip)
		self.setTransformationMode(Qt.SmoothTransformation)
		self.setShapeMode(QGraphicsPixmapItem.BoundingRectShape)

	def __repr__(self):
		return f'{self.__class__.__name__}({self.data.key})'

	def __rich_repr__(self, **kwargs):
		# A repr must not compute anything: it runs wherever the object happens
		# to be formatted, including on a render worker (a log line), and
		# `path()` rebuilds the figure's transform and axis metadata - a QObject
		# holding a QTimer, on the wrong thread. Report the path only when it is
		# already built, and only ask for the bounds on the GUI thread.
		yield 'pixmap_size', f'{prod(self.pixmap().size().toTuple()) * 4 / 1024 / 1024:g} MB'
		path = self.__dict__.get('mapped_path') if isMainThread() else None
		# elementAt() on an empty path reads out of bounds and segfaults, and a
		# plot with no data yet (precipitation at zero) has an empty path
		if path is not None and (pathLen := path.elementCount()):
			yield 'minX', f'{path.elementAt(0).x:g}'
			yield 'maxX', f'{path.elementAt(pathLen - 1).x:g}'
			yield 'minY', f'{path.elementAt(0).y:g}'
			yield 'maxY', f'{path.elementAt(pathLen - 1).y:g}'
		yield from super(Plot, self).__rich_repr__()

	@property
	def log_repr(self) -> str:
		return f'{self.__class__.__name__}({self.data.key.name})'

	def setZValue(self, value: int):
		super(Plot, self).setZValue(self.figure.zValue() + 1)

	def addEffect(self, effect: Type[Effect], name: str | None = None, **effectArgs) -> None:
		name = name or effect.__class__.__name__
		self.effects[name] = effect

	# Section .properties

	def updateAppearance(self) -> None:
		self.scheduleRender()

	@StateProperty(default=None, dependencies={'colors'}, after=updateAppearance)
	def gradient(self) -> Optional[Gradient]:
		if self._gradient:
			return self._gradient

	@gradient.setter
	def gradient(self, value):
		self._gradient = value
		if value:
			self._color = None
			self.updateGradient()

	@gradient.decode
	def gradient(value) -> Gradient:
		if isinstance(value, Gradient):
			pass
		elif isinstance(value, str):
			# A theme's token (`$temperature`) or scale name goes through the theme; a preset's own name is the preset.
			value = Gradient[value] if value in Gradient.presets() else Gradient._decode(value)
		return value

	@property
	def gradientQt(self) -> Gradient.QtGradient:
		if self._gradient:
			return self._gradient.toQGradient(plot=self)

	@StateProperty(default=1.0, after=updateAppearance)
	def weight(self) -> float:
		return getattr(self, '_weight', 1.0)

	@weight.setter
	def weight(self, value: Union[str, float, int]):
		if not isinstance(value, float):
			value = float(value)
		self._weight = sorted((value, 0.0, 10))[1]

	@weight.encode
	def weight(value: float) -> float:
		return round(value, 3)

	@property
	def weight_px(self) -> float:
		return self.figure.parent.plotLineWeight() * self.weight

	# `color` and `gradient` are two properties describing one thing: how this
	# line is painted. Each setter clears the other, so they must not be
	# reverted independently. `color` used to default to an opaque white, and
	# once `_revertOmittedKeys` landed (statekit 01c41d5, "a key removed from
	# state reverts to its default") a plot configured with only `gradient:`
	# had its absent `color:` reverted to that white - which ran the setter
	# below and wiped the gradient. Every gradient in every dashboard rendered
	# as a flat white line. Default to None like `gradient` does: the getter
	# already falls back to the window-text colour, so an unset colour looks
	# identical, but reverting to None leaves `if value:` false and the
	# gradient intact.
	@StateProperty(default=None, allowNone=True, after=updateAppearance)
	def color(self) -> QColor:
		if (color := getattr(self, '_color', None)) is None:
			return colorPalette.windowText().color()
		return color

	@color.setter
	def color(self, value):
		self._color = value
		if value:
			self._gradient = None
			pen = self.pen()
			pen.setColor(value)
			self.setPen(pen)

	@color.decode
	def color(self, value):
		match value:
			case dict() | str():
				# Color reads hex, colour names, channel numbers, oklch(...) and the hue, palette and emission mappings
				try:
					value = Color.decode(value).QColor
				except ValueError:
					UILogger.warning(f'Invalid colors: {value} for plot {self.data.name}')
					value = colorPalette.windowText().color()
			case QColor() | None:
				pass
			case Color():
				value = value.QColor
			case _:
				raise ValueError(f'Invalid colors: {value} for plot {self.data.name}')
		return value

	@color.encode
	def color(value) -> str:
		return value.name().strip('#')

	@color.condition
	def color(self) -> bool:
		return getattr(self, '_gradient', None) is None

	@StateProperty(default=1.0)
	def opacity(self) -> float:
		return super(Plot, self).opacity()

	@opacity.setter
	def opacity(self, value: float):
		if value > 1.0:
			self.data.log.warning(f'Plot opacity must be between 0 and 1. {value} is not valid.')
			value = 1.0
		super(Plot, self).setOpacity(value)

	@opacity.encode
	def opacity(value) -> float:
		return round(value, 3)

	@property
	def figure(self) -> 'Figure':
		return self._figure

	@figure.setter
	def figure(self, value: 'Figure'):
		self._figure = value

	displayType: ClassVar[DisplayType] = DisplayType.LinePlot
	# Bars are drawn per source sample; lines resample and smooth first.
	wantsRawData: ClassVar[bool] = False

	@StateProperty(key='type', sortOrder=0)
	def plotType(self) -> DisplayType:
		return self.displayType

	@plotType.setter
	def plotType(self, value: DisplayType):
		# The class was chosen from `type` when the plot was built (plotClassFor); nothing left to apply.
		# (A body of only `pass` reads to statekit as "inherit the parent's setter".)
		log.debug(f'{self.log_repr}: plot type {value} was applied when the plot was built')

	def valueAnchor(self) -> Optional[float]:
		"""A value the figure's axis must include, or None. Bars are rooted at one."""
		return None

	def valueExtent(self) -> tuple[float, float] | None:
		"""The least and most this plot draws, when that is not simply the extremes of its samples."""
		return None

	@plotType.encode
	def plotType(value: DisplayType) -> str:
		if isinstance(value, DisplayType):
			return value.value
		return value

	@StateProperty(default=DefaultGroup(Qt.SolidLine, 'solid', '', None), after=updateAppearance)
	def dashPattern(self) -> list[int]:
		if isinstance(self._dashPattern, Qt.PenStyle):
			return QPen(self._dashPattern).dashPattern()
		return self._dashPattern

	@dashPattern.setter
	def dashPattern(self, value):
		def convertPattern(value: str) -> list[int]:
			if not isinstance(value, str):
				pattern = value
			elif ',' in value:
				pattern = [int(v) for v in value.strip('[]').split(',') if v.strip().isdigit()]
			elif '-' in value:
				pattern = []
				value = [ch for ch in value]
				lastChar = value[0]
				val = 0
				for ch in value:
					if ch == lastChar:
						val += 1
					else:
						pattern.append(val)
						lastChar = ch
						val = 1
				pattern.append(val)
			if len(pattern) % 2:
				pattern.pop(-1)
			return pattern

		self._dashPattern = convertPattern(value) if not isinstance(value, Qt.PenStyle) else value
		pen = self.pen()
		pen.setDashPattern(self.dashPattern)
		self.setPen(pen)

	@dashPattern.encode
	def dashPattern(value) -> str:
		if value is None:
			return ''
		return ', '.join(str(v) for v in value)

	@StateProperty(key='cap', default=DefaultGroup(Qt.RoundCap, 'round'), allowNone=False, after=updateAppearance)
	def capStyle(self) -> Qt.PenCapStyle:
		return self.pen().capStyle()

	@capStyle.setter
	def capStyle(self, value: Qt.PenCapStyle):
		pen = self.pen()
		pen.setCapStyle(value)
		self.setPen(pen)

	@capStyle.encode
	def capStyle(value) -> str:
		if value is None:
			return 'round'
		try:
			return camelCase(value.name.decode().strip('Cap'), titleCase=False)
		except AttributeError:
			return camelCase(value.name.strip('Cap'), titleCase=False)

	@capStyle.decode
	def capStyle(value) -> Qt.PenCapStyle:
		caps: dict[str, Qt.PenCapStyle] = dict(Qt.PenCapStyle.__members__)
		capNames = list(caps.keys())
		cap = closestStringInList(value, capNames)
		return caps[cap]

	# Section .events
	def onAxisTransform(self, axis: Axis):
		"""Called when an axis is transformed."""
		log.debug(f'{self.log_repr} onAxisTransform({axis.name})')
		self.prepareGeometryChange()

		if QApplication.mouseButtons() & Qt.MouseButton.LeftButton:
			# actively resizing: hold off any pending debounced render
			stopTimerSafe(self.render_delay)
			return

		if not (pixmap := self.pixmap()).isNull():
			new_size = self.figure.rect().size().toSize()
			render_axis = Axis.Neither
			if (axis & Axis.Y) and abs(pixmap.height() - new_size.height()) > 10:
				render_axis |= Axis.Y
			if (axis & Axis.X) and abs(pixmap.width() - new_size.width()) > 10:
				render_axis |= Axis.X
			self.setPixmap(pixmap)
			if render_axis:
				if render_axis & Axis.Y:
					if self.gradient:
						self.updateGradient()
			self.scheduleRender()

	def onDataChange(self):
		"""Called when the data is changed."""
		log.debug(f'{self.log_repr}: onDataChange()')
		self._pathDirty = True
		self.scheduleRender()

	@Slot()
	def onResizeDone(self):
		"""Called when the plot is resized but not while being actively resized."""
		if not self.data.hasData:
			return
		log.debug(f'{self.log_repr}: onResizeDone()')
		self.prepareGeometryChange()
		self._pathDirty = True
		self.scheduleRender()

	# def updateTransform(self):
	# 	self.resetTransform()
	# 	t = QTransform()
	# 	t.translate(self.mapped_path.elementAt(0).x, 0)
	# 	self.setTransform(t)
	# 	self.prepareGeometryChange()
	# 	self.update()

	def updateGradient(self):
		if not self.data.hasData:
			return
		self.gradientQt.update()
		pen = self.pen()
		brush = QBrush(self.gradientQt)
		pen.setBrush(brush)
		self.setPen(pen)

	def mousePressEvent(self, event) -> None:
		pos = event.pos()
		if self.shape().contains(pos):
			event.accept()
			self.figure.signals.clicked.emit(event)
		else:
			event.ignore()
		super(Plot, self).mousePressEvent(event)

	def mouseReleaseEvent(self, event) -> None:
		super(Plot, self).mouseReleaseEvent(event)
		self.showToolTip(event)

	@Slot(QGraphicsSceneMouseEvent)
	def showToolTip(self, event):
		if self.data.hasData is None:
			return
		pos = event.pos()
		x = pos.x()
		graph = self.figure.graph
		x = graph.timeframe.min + timedelta(milliseconds=(x * graph.msPerPixel))
		differance = x - now()

		figure = self.figure
		rect = figure.marginRect
		y = pos.y() - rect.top()

		value_range = figure.dataValueRange
		minVal = value_range.min
		maxVal = value_range.max
		y = maxVal - (maxVal - minVal) * (y / rect.height())
		value = self.data.dataType(y)
		_time = Second(differance.total_seconds()).hour
		value = f'{_time} | {figure.sharedKey.key}: {value}'
		PlotTip.showText(QCursor.pos(), value, timeout=1000)

	# Section .shape
	def containingRect(self) -> QRectF:
		return self.figure.rect()

	def shape(self) -> QPainterPath:
		return self._shape

	# Section .drawing
	def pen(self) -> QPen:
		return self.__pen

	def setPen(self, value: QPen):
		self.__pen = value

	@property
	def _path(self):
		if self._normalPath.elementCount() == 0 and self.data.timeseries:
			self._updatePath()
		return self.data.dataTransform.map(self._normalPath)

	@property
	def mapped_path(self):
		if self._normalPath.elementCount() == 0 and self.data.timeseries:
			self._updatePath()
		return self.data.combinedTransform.map(self._normalPath)

	@property
	def translated_mapped_path(self):
		path = self.cascadePath(self.mapped_path)
		padding = self.img_padding
		path.translate(-path.elementAt(0).x, 0)
		path.translate(padding.width() / 2, padding.height() / 2)
		return path

	def _updatePath(self):
		self.prepareGeometryChange()
		self._normalPath.clear()

	def setPath(self, path: QPainterPath):
		self.__path = path

	def path(self) -> QPainterPath:
		if self.data.hasData:
			return self.cascadePath(self.mapped_path)
		return QPainterPath()

	# Section .cascade
	@StateProperty(key='cascade', default=None, allowNone=True, after=updateAppearance)
	def cascade(self) -> Optional[float]:
		"""This line's place in a cascade of layers over one scale, as a share of the plot height.

		`0.12` (or `12%`) lifts the layer's zero line 12% of the plot height above the bottom and squeezes
		its range into what is left, so several layers of one quantity — cloud at three heights, soil at
		four depths — read as separate bands even when they all sit at zero. Write `0` (or leave it out) for
		the bottom layer. A cascade layer also fades toward transparent as its values fall to zero, so an
		empty layer stays behind the filled one below it.
		"""
		return self._cascadeOffset

	@cascade.setter
	def cascade(self, value):
		self._cascadeOffset = value

	@cascade.decode
	def cascade(value) -> Optional[float]:
		if value is None or value is False:  # `0` is a layer: the bottom one
			return None
		text = str(value).strip()
		share = float(text[:-1]) / 100 if text.endswith('%') else float(text)
		return clamp(share, 0.0, 0.9)

	def cascadePath(self, path: QPainterPath) -> QPainterPath:
		"""Shift a path up to its cascade level: its zero line rises, its top stays where it was.

		The line is scaled about the top of the figure's margins, so a layer at `0.12` draws in the top 88%
		of the plot with its zero line 12% up. Nothing leaves the figure, so no layer is clipped.
		"""
		if (offset := self.cascade) is None or not offset:
			return path
		top = self.figure.marginRect.top()
		transform = QTransform()
		transform.translate(0, top)
		transform.scale(1, 1 - offset)
		transform.translate(0, -top)
		return transform.map(path)

	def cascadeAlpha(self) -> float:
		"""How strongly a cascade layer draws: 1 when it fills its share of the scale, 0.2 when it sits at zero."""
		offset = self.cascade
		if offset is None or not self.data.hasData:
			return 1.0
		values = self.data.data[1]
		span = self.figure.dataValueRange.range or 1
		try:
			level = float(np.mean(np.abs(values)) / span)
		except (TypeError, ValueError, ZeroDivisionError):
			return 1.0
		return clamp(0.2 + 0.8 * min(level, 1.0), 0.0, 1.0)

	def split_path(self, single_path: QPainterPath) -> List[QPainterPath]:
		start = single_path.elementAt(0)
		unit_pixel = self.figure.unit_pixel
		if unit_pixel < 1:
			unit_pixel = 1

		newPath = QPainterPath()
		newPath.moveTo(start.x, start.y)
		sub_paths = [newPath]

		skip_count = 0
		skipStart = start

		for i in range(1, single_path.elementCount()):
			current = single_path.elementAt(i)
			previous = single_path.elementAt(i - 1)

			if abs(current.y - previous.y) * unit_pixel < 1:
				if skip_count == 0:
					skipStart = previous
				skip_count += 1
			else:
				if skip_count > 5:
					if sub_paths[-1].elementCount() < 5:
						sub_paths.pop()

					skipped_section = QPainterPath()
					skipped_section.moveTo(skipStart.x, skipStart.y)
					skipped_section.lineTo(previous.x, previous.y)

					sub_paths.append(skipped_section)
					sub_paths.append(QPainterPath())
					sub_paths[-1].moveTo(previous.x, previous.y)
				skip_count = 0
				sub_paths[-1].lineTo(current.x, current.y)
		return sub_paths

	def _fix_shape(self) -> List[QPainterPath]:
		# ! For whatever reason, QPainterPath.simplify() removes significant chunks of the path
		# ! when there are spans of straight lines. This function splits the path into multiple
		# ! sub-paths, each of which is simplified individually.
		log.verbose(f'{self.log_repr}: Updating shape')

		self.prepareGeometryChange()
		qp = QPainterPathStroker()
		weight = self.weight_px
		weight = sorted((weight, 30, length_px(Length.Centimeter(1))))[1]
		qp.setWidth(weight)
		qp.setCapStyle(Qt.RoundCap)
		path = QPainterPath(self.translated_mapped_path)
		path_split = self.split_path(path)
		return self.merge_paths(path_split, qp)

	@Slot(QPainterPath)
	def _set_shape(self, shape_):
		self.prepareGeometryChange()
		# shape_.translate(shape_.elementAt(0).x, 0)
		# padding = self.img_padding
		# shape_.translate(-padding.width() / 2, -padding.height() / 2)
		self._shape = shape_


	def updateScale(self):
		if self.pixmap().isNull():
			return QGraphicsPixmapItem.setScale(self, 1)

		padding = self.img_padding
		pixmap_height = self.pixmap().height() - padding.height()
		pixmap_height /= LevityDashboard.view.devicePixelRatioF()

		expected_height = self.expected_size.height()

		scale = expected_height / pixmap_height

		t = QTransform.fromTranslate(self.mapped_path.elementAt(0).x, 0)
		t.translate(-padding.width()/2, -padding.height()/2)
		t.scale(scale, scale)
		self.setTransform(t)

		# self._shape = self._shape_normal.translated(*weight_offset.toTuple())

	def merge_paths(self, paths, qp):
		log.verbose(f'{self.log_repr}: Merging {len(paths)} paths', verbosity=2)
		path = QPainterPath()
		path.setFillRule(Qt.WindingFill)
		for p in paths:
			p.setFillRule(Qt.WindingFill)
			p = qp.createStroke(p)
			path = path.united(p)
		return path.simplified()

	def scheduleRender(self):
		if self.data.hasData:
			log.debug(f'{self.log_repr}: Scheduling render')
			if self.painter.status.is_active:
				self.painter.cancel()
			if self.baker.status.is_active:
				self.baker.cancel()
			if self.shaper.status.is_active:
				self.shaper.cancel()
			# trailing-edge debounce: restarting on every call coalesces bursts
			# (multi-source startup, rapid updates) into a single render
			startTimerSafe(self.render_delay)

	@Slot(object)
	def _setPixmap(self, pixmap: QPixmap) -> None:
		pixmap or self.pixmap()
		w, h = pixmap.size().toTuple()

		if (channel_size := w * h) * (pixmap.depth() // 8) >= self.scene().view.maxTextureSize:
			ratio = w / h
			new_width = sqrt(channel_size * ratio)
			QGraphicsPixmapItem.setPixmap(self, pixmap.scaledToWidth(new_width))
		else:
			QGraphicsPixmapItem.setPixmap(self, pixmap)

		self.updateScale()

	@property
	def expected_size(self) -> QSize:
		contentsWidth = (self.data.data[0][-1] - min(
			self.data.data[0][0], self.figure.graph.timeframe.historicalStart.timestamp()
		)) * self.figure.graph.pixelsPerSecond
		contentsWidth = min(contentsWidth, self.mapped_path.boundingRect().width())
		return QSizeF(contentsWidth, self.figure.height()).toSize()

	def glowChanged(self):
		self.updateAppearance()

	@property
	def img_padding(self) -> QSize:
		weight = self.weight_px
		if (glow := self.glow) is not None:
			# room for the halo on both sides of the line
			weight += 2 * glow.reach_px(weight)
		if self._pins:
			# A glyph is set on the line or row at its centre and reaches past it by about its own size (a weather
			# icon's rays, an arrow's head), beyond the figure when the row is thin: room on every side, or the
			# picture cuts it off.
			size = pinSizePx({**PIN_DEFAULTS, **self._pins}, getDPI(self.scene().view.screen()))
			weight = max(weight, size * 1.4 + 2 * shadows.castRoom(size, *MARK_SHADOW[:2]))
		if self._drawsLine:
			weight = max(weight, self.weight_px + 2 * shadows.castRoom(self.weight_px, *LINE_SHADOW[:2]))
		weight = int(weight) + 1
		weight *= self.scene().view.devicePixelRatio()
		return QSize(weight, weight)

	def _sunCast(self, size: float, depth: float, softness: float, strength: float) -> Optional[shadows.Cast]:
		"""The shadow a mark of this plot throws, or None on a graph that is drawn flat (`shadow: false`)."""
		return shadows.sunCast(size, depth, softness, strength) if self.figure.parent.shadow else None

	def _lineCast(self) -> Optional[shadows.Cast]:
		"""The shadow the line throws in the light there is now; it thins out with an empty cascade layer."""
		depth, softness, strength = LINE_SHADOW
		return self._sunCast(self.weight_px, depth, softness, strength * self.cascadeAlpha())

	def _renderExtras(self, path: QPainterPath) -> dict:
		"""Plain values a subclass wants painted besides the path: resolved here, on the GUI thread, since
		the painter worker may read no scene graph. `path` is already in the pixmap's coordinates."""
		return {}

	def _render_paint(self, size: QSize, dpr: float, pen: QPen, path: QPainterPath, glow=None, extras=None) -> QImage:
		# Runs on the painter worker thread. Everything the caller passes in
		# is a plain value (no live scene-graph references), so this is pure
		# computation + painting into a QImage - Qt supports QImage painting
		# off the GUI thread; QPixmap it does NOT. The QImage is converted to
		# a QPixmap on the GUI thread in _render_finish.
		log.debug(f'{self.log_repr}: Rendering')
		img = QImage(size, QImage.Format.Format_ARGB32_Premultiplied)
		img.setDevicePixelRatio(dpr)
		img.fill(Qt.transparent)
		painter = EffectPainter(img)
		paintGlow(painter, path, pen.brush(), pen.widthF(), glow)
		painter.setPen(pen)
		painter.drawPath(path)
		painter.end()
		return img

	def _render_finish(self, image: QImage):
		# GUI thread (Worker on_result). The paint worker produced a QImage;
		# converting to a QPixmap and baking the shadow (QGraphicsScene.render)
		# are GUI-thread-only operations, so they happen here.
		log.verbose(f'{self.log_repr}: Rendering complete', verbosity=3)
		pix = QPixmap.fromImage(image) if isinstance(image, QImage) else image
		if self.effects:
			pix = _get_shadow_renderer_scene().bakeEffects(pix, *self.effects.values())
		self._setPixmap(pix)
		self.data.pendingUpdate = None
		self._applyFillEffect()

	_fillEffectRequest = None
	_fillEffect = None

	def _applyFillEffect(self) -> None:
		"""Dress the fill in its `effect` (the text effects, `shapeeffect.py`): one picture of the area under the line, a child of this plot,
		made again only when the area changes. (GUI thread.)"""
		request = self._fillEffectRequest
		if request is None:
			if self._fillEffect is not None:
				self._fillEffect.dispose()
				self._fillEffect = None
			return
		from LevityDash.lib.ui.frontends.PySide.shapeeffect import ShapeEffect
		if self._fillEffect is None:
			self._fillEffect = ShapeEffect(self, z=-0.5)
			self._fillEffect.setReveal(None)
		effects, path, ink, unit = request
		self._fillEffect.set(effects, path, ink, unit)

	@cached_property
	def painter(self) -> Worker:
		return Worker.create_worker(self._render_paint, on_result=self._render_finish, immortal=True)

	# Retained for scheduleRender's cancel() checks; the bake now runs inline in
	# _render_finish, so the "baker" is just the paint worker.
	@cached_property
	def baker(self) -> Worker:
		return self.painter

	@cached_property
	def shaper(self) -> Worker:
		return Worker.create_worker(self._fix_shape, on_result=self._set_shape, immortal=True)

	def render(self):
		# Resolve everything scene-graph-derived here, on the GUI thread:
		# path/gradient rebuild (prepareGeometryChange, item pen/brush state),
		# and reading scene()/view/figure geometry. What's left (size, dpr,
		# pen, path) are plain values with no live scene-graph references, so
		# handing them to the paint worker is safe - see _render_paint.
		if self.painter.status is Worker.Status.Running:
			# A previous run is still genuinely executing. scheduleRender's
			# cancel() can't interrupt an already-running QRunnable (only a
			# still-queued one) - it just force-sets status to Canceled
			# without actually stopping the thread. Overwriting
			# self.painter.args here would race with that in-flight run
			# reading/using the old QPainterPath, which crashed intermittently
			# (SIGSEGV in QPainterPath::elementAt while rich's
			# tracebacks_show_locals reprs the args of an unrelated error).
			# Retry once it's had a chance to finish instead of touching args.
			startTimerSafe(self.render_delay)
			return

		if self.scene() is None:
			return  # the board was rebuilt (the night theme) and this graph taken off it
		log.verbose(f'{self.log_repr}: Starting render', verbosity=3)
		weight = self.weight_px

		if self._pathDirty:
			self._pathDirty = False
			self._updatePath()

		if self.gradient: self.updateGradient()

		dpr = self.scene().view.devicePixelRatio()
		size = self.expected_size
		size *= dpr

		# Add a bit of padding to the sides
		padding = self.img_padding
		size += padding

		pen = self.pen()
		pen.setWidthF(weight)
		if (alpha := self.cascadeAlpha()) < 1:
			# An empty cascade layer sits behind the one below it: its line thins out with its values.
			colour = QColor(pen.color())
			colour.setAlphaF(colour.alphaF() * alpha)
			pen.setColor(colour)
		path = self.cascadePath(self.mapped_path)

		path.translate(-path.elementAt(0).x, 0)
		path.translate(padding.width() / 2, padding.height() / 2)
		if self.gradient:
			# The gradient is laid out over the figure, and the path has just moved down by the padding.
			brush = QBrush(pen.brush())
			brush.setTransform(brush.transform() * QTransform.fromTranslate(0, padding.height() / 2))
			pen.setBrush(brush)

		self.painter.args = (size, dpr, pen, path, self.glow, self._renderExtras(path))
		self.painter.start()
		self.shaper.start(priority=0)


	def _debug_paint(self, painter, option, widget):
		self._normal_paint(painter, option, widget)
		painter.setPen(self._debug_paint_color)
		fill = painter.pen().color()
		fill.setAlpha(50)
		painter.setBrush(fill)
		painter.drawPath(self._shape)

# Section LinePlot
class LinePlot(Plot):
	_gradient: bool = False

	def __init__(self, *args, **kwargs):
		self._fill = False
		self.penOffsetScaler = None
		self.penOffset = None
		self._shape = None
		self._dashPattern = None
		super(LinePlot, self).__init__(*args, **kwargs)

	_thickness: Optional[dict] = None
	_pins: Optional[dict] = None
	_fillSpec: Optional[dict] = None
	#: Marks sit in a row at this height (0..1) unless the pins say `at:`; None rides the line.
	_rowAt: Optional[float] = None
	_drawsLine: bool = True
	#: The acquire behind `_thickness['key']` / `_pins['key']` when the key came from a
	#: `.levity` slot. Holds the text the file said, so encode writes the expression back.
	_thicknessSource: Optional[KeySource] = None
	_pinsSource: Optional[KeySource] = None

	def _swapValueSource(self, attr: str, text: Optional[str], label: str) -> Optional[KeySource]:
		"""Open the source for ``text`` and release the one ``attr`` holds, keeping it when
		the text has not changed — a reload sets the same value again, and re-acquiring
		would drop the computed key to zero in between."""
		current = getattr(self, attr, None)
		if text is None:
			if current is not None:
				current.release()
				setattr(self, attr, None)
			return None
		if current is not None and current.text == text:
			return current
		fresh = openValueSource(text, label=f'{label} key', effect='the line draws without it')
		if not isinstance(fresh, KeySource):
			fresh = None
		if current is not None:
			current.release()
		setattr(self, attr, fresh)
		return fresh

	@StateProperty(default=None, allowNone=True, after=Plot.updateAppearance)
	def thickness(self) -> Optional[dict]:
		"""Line width that follows another key: `{key: environment.wind.speed.speed, weight: [0.2, 1.2]}`.

		`key` may be an expression (`max(environment.wind.speed.speed, today)`), published as a
		computed key. `weight` is the thin and thick end in the units `weight` uses; `range: [lo, hi]`
		pins the values they stand for (default: the lowest and highest in view). Clamped outside it.
		"""
		return self._thickness

	@thickness.setter
	def thickness(self, value: Optional[dict]):
		text = value.get('key') if value else None
		# No acquire for an expression: its computed key has no history to plot, so `sideSeries`
		# keeps the text and evaluates it per sample.
		source = self._swapValueSource('_thicknessSource', text if text and _isPlainKey(text) else None, 'thickness')
		if value is not None and source is not None:
			value = {**value, 'key': source.key}
		self._thickness = value

	@thickness.encode
	def thickness(self, value: Optional[dict]) -> Optional[dict]:
		if value is not None and self._thicknessSource is not None:
			return {**value, 'key': self._thicknessSource.text}
		return value

	@thickness.decode
	def thickness(value) -> Optional[dict]:
		if not value:
			return None
		if not isinstance(value, Mapping) or 'key' not in value:
			raise ValueError(f'thickness needs a mapping with a key, not {value!r}')
		weight = [float(w) for w in value.get('weight', (0.2, 1.0))]
		span = value.get('range')
		if len(weight) != 2 or (span is not None and len(span) != 2):
			raise ValueError('thickness weight and range each take two numbers')
		return {'key': str(value['key']), 'weight': weight, 'range': None if span is None else [float(v) for v in span]}

	@StateProperty(default=None, allowNone=True, after=Plot.updateAppearance)
	def pins(self) -> Optional[dict]:
		"""Marks from another key riding the line, each at its own time and height: condition glyphs, say.

		`{key: environment.condition.icon, size: 14, offset: -1.2, spacing: 1.6, color: '#ffd400'}`.
		`key` may be an expression, published as a computed key.
		`size` is pixels (or `5mm`); `offset` is in sizes, negative above the line; `spacing` is the least
		gap between marks in sizes. An icon value draws as its glyph. Other values need `steps`
		(`[[0, wi:day-sunny], [0.05, wi:showers], [0.3, wi:rain]]`: a number takes the last row it reaches)
		or `map` (`{0: 'wi:day-sunny'}`: exact values; a value it leaves out gets no mark); with neither, the value prints as text.
		`at` (0 bottom to 1 top of the figure) sets every mark at that height instead of on the line,
		which makes a row of glyphs: a condition timeline. A `strip` plot draws only that row.
		`only: peaks | troughs | extremes` puts pins only where the line turns (a turn must stand out by
		`prominence`, a share of the line's range, default 0.15), each taking the pin value nearest that time:
		with the line's own key and no steps, that prints the day's highs and lows; with a condition key,
		an icon at each. Troughs take the offset's opposite side.
		`glyph` draws one glyph for every value (`wi:direction-up`) and `rotate` turns it by the value read as
		degrees clockwise, plus the number of degrees `rotate` gives (`rotate: 180` makes wind direction,
		which names where the wind comes from, point the way it blows). `rotate: true` adds nothing.
		"""
		return self._pins

	@pins.setter
	def pins(self, value: Optional[dict]):
		text = value.get('key') if value else None
		# No acquire for an expression: its computed key has no history to plot, so `sideSeries`
		# keeps the text and evaluates it per sample.
		source = self._swapValueSource('_pinsSource', text if text and _isPlainKey(text) else None, 'pins')
		if value is not None and source is not None:
			value = {**value, 'key': source.key}
		self._pins = value

	@pins.encode
	def pins(self, value: Optional[dict]) -> Optional[dict]:
		if value is not None and self._pinsSource is not None:
			return {**value, 'key': self._pinsSource.text}
		return value

	@pins.decode
	def pins(value) -> Optional[dict]:
		if not value:
			return None
		if not isinstance(value, Mapping) or 'key' not in value:
			raise ValueError(f'pins needs a mapping with a key, not {value!r}')
		steps = sorted(([float(t), str(g)] for t, g in value.get('steps', ())), key=lambda row: row[0])
		return {
			'key':     str(value['key']), 'steps': steps, 'map': {str(k): str(v) for k, v in dict(value.get('map', {})).items()},
			'size':    value.get('size', 14), 'offset': float(value.get('offset', -1.2)), 'spacing': float(value.get('spacing', 1.6)),
			'color':   value.get('color'), 'glyph': None if value.get('glyph') is None else str(value['glyph']),
			'rotate':  None if value.get('rotate') in (None, False) else (0.0 if value['rotate'] is True else float(value['rotate'])),
			**({'at': clamp(float(value['at']), 0.0, 1.0)} if value.get('at') is not None else {}),
			'only':    _pinsOnly(value.get('only')), 'prominence': clamp(float(value.get('prominence', 0.15)), 0.01, 1.0),
		}

	@StateProperty(default=None, allowNone=True, after=Plot.updateAppearance)
	def fill(self) -> Optional[dict]:
		"""The space under the line filled with the line's own colour or gradient: `{opacity: 0.25, base: 50}`.

		`opacity` is how strong the fill is (default 0.25); `fade: true` fades it out toward the baseline. `base` is the value it reaches, in the unit of the
		data and held inside the axis range; without it the fill reaches the bottom of the figure. `true` is
		the defaults and a number is the opacity. A line and a fill of one key is `fill` on the line; an
		`area` plot is the fill alone.
		"""
		return self._fillSpec

	@fill.setter
	def fill(self, value: Optional[dict]):
		self._fillSpec = value
		if self.data is not None and getattr(self, 'figure', None) is not None and (value or {}).get('base') is not None:
			self.figure.dataValueRange.emitChanged()

	@fill.decode
	def fill(value) -> Optional[dict]:
		if value in (None, False):
			return None
		if value is True:
			return {'opacity': 0.25, 'base': None, 'fade': False}
		if isinstance(value, (int, float)):
			return {'opacity': clamp(float(value), 0.0, 1.0), 'base': None, 'fade': False}
		if not isinstance(value, Mapping):
			raise ValueError(f'fill needs true, an opacity or a mapping, not {value!r}')
		base = value.get('base')
		spec = {
			'opacity': clamp(float(value.get('opacity', 0.25)), 0.0, 1.0), 'base': None if base is None else float(base),
			'fade': bool(value.get('fade', False)),
		}
		if (effect := value.get('effect')) is not None:
			spec['effect'] = text_effect.parseAll(effect) or None
		return spec

	@fill.encode
	def fill(self, value):
		if not value or not value.get('effect'):
			return value
		encoded = [e.encode() for e in value['effect']]
		return {**value, 'effect': encoded[0] if len(encoded) == 1 else encoded}

	def valueAnchor(self) -> Optional[float]:
		return None if not self._fillSpec else self._fillSpec.get('base')

	def _fillPath(self, path: QPainterPath) -> QPainterPath:
		"""The line's path closed down to the fill's baseline, in the pixmap's own coordinates."""
		base = self._fillSpec.get('base')
		pad = self.img_padding.height() / 2
		if base is None:
			bottom = self.figure.height() + pad
		else:
			axis = self.figure.dataValueRange
			low, high = axis.min, axis.max
			share = (clamp(base, low, high) - low) / ((high - low) or 1.0)
			bottom = self.figure.figureTransform.map(QPointF(0, share)).y() + pad
		filled = QPainterPath(path)
		end = path.currentPosition()
		filled.lineTo(end.x(), bottom)
		filled.lineTo(path.elementAt(0).x, bottom)
		filled.closeSubpath()
		return filled

	def delete(self):
		"""Give both acquires back; a plot torn down must not hold an expression up."""
		self._swapValueSource('_thicknessSource', None, 'thickness')
		self._swapValueSource('_pinsSource', None, 'pins')

	def _renderExtras(self, path: QPainterPath) -> dict:
		extras = {}
		if self._drawsLine:
			extras['cast'] = self._lineCast()
		self._fillEffectRequest = None
		if self._fillSpec and self.data.hasData and self._drawsLine and self._fillSpec.get('effect'):
			# dressed by a `ShapeEffect` over the picture (`_applyFillEffect`), not painted into it
			filled = self._fillPath(path)
			ink = QColor(self.pen().color())
			if (gradient := self.pen().brush().gradient()) is not None and gradient.stops():
				ink = QColor(gradient.stops()[len(gradient.stops()) // 2][1])
			ink.setAlphaF(ink.alphaF() * self._fillSpec['opacity'] * self.cascadeAlpha())
			self._fillEffectRequest = (text_effect.parseAll(self._fillSpec['effect']), filled, ink, max(filled.boundingRect().height() * 0.3, 8.0))
		elif self._fillSpec and self.data.hasData and self._drawsLine:
			extras['fill'] = self._fillPath(path)
			extras['fillOpacity'] = self._fillSpec['opacity'] * self.cascadeAlpha()
			extras['fillFade'] = self._fillSpec.get('fade', False)
		if not self.data.hasData or not (self._thickness or self._pins):
			return extras
		# The sample times come back out of the normalised x the path was built from: the data itself can be
		# re-cut at another resolution between a path build and this render, and would no longer line up with it.
		seconds = self.figure.figureTimeRangeMaxMin.total_seconds()
		if seconds <= 0:
			return extras
		times = self.data.graph.timeframe.start.timestamp() + np.asarray(self.data.normalizedX) * seconds
		count = path.elementCount()
		# The path is a lead-in point, one point per sample and a closing point that Qt drops when it repeats the last.
		if count not in (len(times) + 1, len(times) + 2):
			return extras
		tail = count - len(times) - 1
		xs = np.array([path.elementAt(i).x for i in range(count)])
		ys = np.array([path.elementAt(i).y for i in range(count)])
		if self._thickness and (side := self.data.sideSeries(self._thickness['key'])) is not None:
			widths = variableWidths(times, *side, self._thickness['weight'], self._thickness.get('range'))
			if widths is not None:
				scale = self.figure.parent.plotLineWeight()
				widths = widths * scale
				extras['ribbon'] = ribbonPath(xs, ys, np.concatenate(([widths[0]], widths, [widths[-1]] * tail)))
		if self._pins and (side := self.data.sideSeries(self._pins['key'])) is not None:
			screen = self.scene().view.screen()
			config = {**PIN_DEFAULTS, **({'at': self._rowAt} if self._rowAt is not None else {}), **self._pins}
			rowY = None
			if config.get('at') is not None:
				rowY = self.figure.figureTransform.map(QPointF(0, config['at'])).y() + self.img_padding.height() / 2  # the path is already inside the padding
			if self.data.graph.timeframe.wholeHours:
				# the live reading joins the hourly ones at the present minute, where the window's edge could cut its pin
				onHour = [(t, v) for t, v in zip(*side) if t % 3600 == 0]
				side = [t for t, _ in onHour], [v for _, v in onHour]
			extras['pinCast'] = self._sunCast(pinSizePx(config, getDPI(screen)), *MARK_SHADOW)
			extras['pins'] = pinPath(times, xs[1:count - tail], ys[1:count - tail], *side, config, getDPI(screen), rowY)
			color = self._pins.get('color')
			# A row has no line to borrow its colour from: the text colour, unless the pins say.
			extras['pinColor'] = Color.decode(color).QColor if color else (None if self._drawsLine else Color.text.QColor)
		return extras

	def _render_paint(self, size: QSize, dpr: float, pen: QPen, path: QPainterPath, glow=None, extras=None) -> QImage:
		extras = extras or {}
		img = QImage(size, QImage.Format.Format_ARGB32_Premultiplied)
		img.setDevicePixelRatio(dpr)
		img.fill(Qt.transparent)
		painter = EffectPainter(img)
		if (cast := extras.get('cast')) is not None:
			line = extras.get('ribbon')
			shadows.paintCast(painter, _strokeOutline(path, pen) if line is None else line, cast, dpr)
		if (cast := extras.get('pinCast')) is not None and (pins := extras.get('pins')) is not None:
			shadows.paintCast(painter, pins, cast, dpr)
		if (fill := extras.get('fill')) is not None:
			painter.save()
			painter.setRenderHint(QPainter.RenderHint.Antialiasing)
			painter.setOpacity(extras.get('fillOpacity', 0.25))
			painter.setPen(Qt.NoPen)
			painter.setBrush(pen.brush())
			painter.drawPath(fill)
			if extras.get('fillFade'):
				# Nothing else is drawn yet, so masking the fill's box fades the fill alone: full strength at its
				# highest point, nothing at its baseline.
				box = fill.boundingRect()
				fade = QLinearGradient(box.topLeft(), box.bottomLeft())
				fade.setColorAt(0, QColor(0, 0, 0, 255))
				fade.setColorAt(1, QColor(0, 0, 0, 0))
				painter.setOpacity(1)
				painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_DestinationIn)
				painter.fillRect(box, QBrush(fade))
			painter.restore()
		if self._drawsLine:
			paintGlow(painter, path, pen.brush(), pen.widthF(), glow)
		if not self._drawsLine:
			pass
		elif (ribbon := extras.get('ribbon')) is not None:
			painter.setRenderHint(QPainter.RenderHint.Antialiasing)
			painter.setPen(Qt.NoPen)
			painter.setBrush(pen.brush())
			painter.drawPath(ribbon)
		else:
			painter.setPen(pen)
			painter.drawPath(path)
		if (pins := extras.get('pins')) is not None:
			painter.setRenderHint(QPainter.RenderHint.Antialiasing)
			painter.setPen(Qt.NoPen)
			painter.setBrush(extras.get('pinColor') or pen.brush())
			painter.drawPath(pins)
		painter.end()
		return img

	def __getValues(self) -> list[QPointF]:
		return self.data.plotValues

	def _updatePath(self):
		values = self.__getValues()
		x = sum((value.x() for value in values[:3])) / 3 - values[0].x()
		y = sum((value.y() for value in values[:3])) / 3 - values[0].y()
		start = values[0] - QPointF(x, y)
		end = values[-1]
		path = self._normalPath
		path.clear()
		path.moveTo(start)
		for value in values:
			path.lineTo(value)
		path.lineTo(end)

	def __spline(self):
		'''Currently broken.  Needs to be updated to the format found in __linear()'''

		path, xa, ya = self.__getValues()
		points = [QPointF(x, y) for x, y in zip(xa, ya)]
		path.moveTo(points[0])
		factor = .15
		for p in range(len(points) - 2):
			p2 = points[p + 1]
			target = QLineF(p2, points[p + 2])
			reverseTarget = QLineF.fromPolar(
				target.length() * factor, target.angle() + 180
			).translated(p2)
			if not p:
				path.quadTo(reverseTarget.p2(), p2)
			else:
				p0 = points[p - 1]
				p1 = points[p]
				source = QLineF(p0, p1)
				current = QLineF(p1, p2)
				targetAngle = target.angleTo(current)
				if 90 < targetAngle < 270:
					ratio = abs(np.sin(np.radians(targetAngle)))
					reverseTarget.setLength(reverseTarget.length() * ratio)
				reverseSource = QLineF.fromPolar(
					source.length() * factor, source.angle()
				).translated(p1)
				sourceAngle = current.angleTo(source)
				if 90 < sourceAngle < 270:
					ratio = abs(np.sin(np.radians(sourceAngle)))
					reverseSource.setLength(reverseSource.length() * ratio)
				path.cubicTo(reverseSource.p2(), reverseTarget.p2(), p2)

		final = QLineF(points[-3], points[-2])
		reverseFinal = QLineF.fromPolar(
			final.length() * factor, final.angle()
		).translated(final.p2())
		path.quadTo(reverseFinal.p2(), points[-1])
		path.setFillRule(Qt.OddEvenFill)
		return path

	def __cubic(self) -> QPainterPath:
		'''Currently broken.  Needs to be updated to the format found in __linear()'''

		path, x, y = self.__getValues()
		i = 0
		while i < len(x) - 3:
			c1 = QPointF(x[i], y[i])
			c2 = QPointF(x[i], y[i])
			# c2 = QPointF(x[i + 1], y[i + 1])
			endPt = QPointF(x[i + 1], y[i + 1])
			i += 2
			path.cubicTo(c1, c2, endPt)
		return path

	def __quadratic(self) -> QPainterPath:
		'''Currently broken.  Needs to be updated to the format found in __linear()'''

		path, x, y = self.__getValues()
		i = 0
		while i < len(x) - 2:
			c = QPointF(x[i], y[i])
			endPt = QPointF(x[i + 1], y[i + 1])
			i += 2
			path.quadTo(c, endPt)
		return path


# What a pins mapping falls back to for a key it leaves out (state may hand it back with defaults dropped).
PIN_DEFAULTS = {'steps': [], 'map': {}, 'size': 14, 'offset': -1.2, 'spacing': 1.6, 'color': None, 'glyph': None, 'rotate': None, 'only': None, 'prominence': 0.15}


def _pinsOnly(value) -> Optional[str]:
	"""Where pins go: everywhere (None), or only on the line's `peaks`, `troughs` or both (`extremes`)."""
	if value is None:
		return None
	value = str(value).strip().lower()
	if value in ('peaks', 'highs'):
		return 'peaks'
	if value in ('troughs', 'lows'):
		return 'troughs'
	if value in ('extremes', 'extrema', 'both'):
		return 'extremes'
	raise ValueError(f'pins only must be peaks, troughs or extremes, not {value!r}')


def extremeTimes(times: np.ndarray, ys: np.ndarray, kind: str, prominence: float) -> list[tuple[float, int]]:
	"""The times of the line's peaks and troughs, with the way each one points (-1 above the line, 1 below).

	`ys` are pixels, so a peak is a low `y`. A turn counts when it stands out from its surroundings by
	`prominence` of the line's whole range, which leaves out wobble.
	"""
	if len(ys) < 3:
		return []
	from scipy.signal import find_peaks

	span = float(np.ptp(ys))
	if span <= 0:
		return []
	found = []
	if kind in ('peaks', 'extremes'):
		found += [(float(times[i]), -1) for i in find_peaks(-ys, prominence=prominence * span)[0]]
	if kind in ('troughs', 'extremes'):
		found += [(float(times[i]), 1) for i in find_peaks(ys, prominence=prominence * span)[0]]
	return sorted(found)


def variableWidths(times: np.ndarray, sideTimes: np.ndarray, sideValues: list, weight: Sequence[float], span: Optional[Sequence[float]]) -> Optional[np.ndarray]:
	"""A line weight for each of `times`, taken from another series laid over them.

	The series is read at each time (held at its ends), then spread across `span` (default its own
	extremes in view) and mapped onto `weight`. None when its values are not numbers.
	"""
	try:
		values = np.array([float(v) for v in sideValues])
	except (TypeError, ValueError):
		return None
	at = np.interp(times, sideTimes, values)
	low, high = (float(at.min()), float(at.max())) if span is None else span
	share = np.clip((at - low) / ((high - low) or 1.0), 0.0, 1.0)
	return weight[0] + share * (weight[1] - weight[0])


def ribbonPath(xs: np.ndarray, ys: np.ndarray, widths: np.ndarray) -> QPainterPath:
	"""A closed outline of the line through (xs, ys), `widths` thick at each point."""
	path = QPainterPath()
	path.setFillRule(Qt.WindingFill)
	if len(xs) < 2:
		return path
	dx, dy = np.gradient(xs), np.gradient(ys)
	length = np.hypot(dx, dy)
	length[length == 0] = 1.0
	nx, ny = -dy / length * widths / 2, dx / length * widths / 2
	left = list(zip(xs + nx, ys + ny))
	right = list(zip(xs - nx, ys - ny))
	path.moveTo(*left[0])
	for point in left[1:] + right[::-1]:
		path.lineTo(*point)
	path.closeSubpath()
	return path


def pinChoice(value: Any, config: Mapping) -> tuple[str, Optional[QFont], Any]:
	"""What to draw for one pinned value: text, the icon font it needs (None for plain text), and a vector icon.

	A vector glyph (`kl:`, `vec:`, `meteo:` ...) has no character, so it comes back as the third item with empty text.
	"""
	from LevityDash.lib.ui.icons import getIcon, Icon

	def resolve(name: str):
		if re.fullmatch(r'[a-z]+:[\w-]+', name):
			try:
				icon = getIcon(name)
				if getattr(icon, 'isVector', False):
					return '', None, icon
				return icon.unicode, QFont(icon.font), None
			except Exception:
				pass
		return name, None, None

	if isinstance(value, Icon):
		if getattr(value, 'isVector', False):
			return '', None, value
		return value.unicode, QFont(value.font), None
	# A comparison gives True or False; `true` is how YAML 1.2 keys it.
	names = (str(value), str(value).lower()) if isinstance(value, (bool, np.bool_)) else (str(value),)
	if (name := next((n for n in names if n in config['map']), None)) is not None:
		return resolve(config['map'][name])
	if config['map'] and not config['steps']:
		return '', None, None  # a value the map does not name has no mark
	if config['steps']:
		try:
			number = float(value)
		except (TypeError, ValueError):
			return str(value), None, None
		reached = [row for row in config['steps'] if row[0] <= number]
		return resolve(reached[-1][1]) if reached else ('', None, None)
	return resolve(str(value))


def pinText(value: Any, config: Mapping) -> tuple[str, Optional[QFont]]:
	"""What to draw for one pinned value: text, and the icon font it needs (None for plain text)."""
	text, font, _ = pinChoice(value, config)
	return text, font


def pinSizePx(config: Mapping, dpi: float) -> float:
	"""A pins mapping's `size` in pixels: a number is pixels, `4mm`/`0.5cm` are physical."""
	size = config['size']
	if isinstance(size, (int, float)):
		return float(size)
	return float(re.sub(r'[a-z]+$', '', str(size))) * dpi / (25.4 if str(size).endswith('mm') else 2.54 if str(size).endswith('cm') else 1)


def pinPath(times: np.ndarray, xs: np.ndarray, ys: np.ndarray, pinTimes: np.ndarray, pinValues: list, config: Mapping, dpi: float, rowY: Optional[float] = None) -> QPainterPath:
	"""The glyphs for a pinned series, set on the line through (xs, ys) at each pin's own time, or all at `rowY` (a row)."""
	size = pinSizePx(config, dpi)
	path = QPainterPath()
	lastX = -np.inf
	candidates = [(t, value, -1) for t, value in zip(pinTimes, pinValues)]
	if config.get('only') and len(pinTimes):
		pinTimes = np.asarray(pinTimes)
		nearest = lambda t: int(np.clip(np.searchsorted(pinTimes, t), 1, len(pinTimes) - 1)) if len(pinTimes) > 1 else 0
		candidates = []
		for t, way in extremeTimes(times, ys, config['only'], config['prominence']):
			i = nearest(t)
			if len(pinTimes) > 1 and abs(pinTimes[i - 1] - t) < abs(pinTimes[i] - t):
				i -= 1
			candidates.append((t, pinValues[i], way))
	for t, value, way in candidates:
		if not times[0] <= t <= times[-1]:
			continue
		x = float(np.interp(t, times, xs))
		if x - lastX < config['spacing'] * size:
			continue
		angle = None
		if config['rotate'] is not None:
			try:
				angle = float(value) + config['rotate']
			except (TypeError, ValueError):
				continue
		text, font, vector = pinChoice(config['glyph'] if config['glyph'] else value, config)
		if vector is not None:
			# Path data, not a character: the glyph's square box centred on the pin, turned about its middle.
			below = -1 if (config.get('only') and way > 0) else 1
			y = rowY if rowY is not None else float(np.interp(t, times, ys)) + below * config['offset'] * size
			place = QTransform().translate(x, y)
			if angle is not None:
				place.rotate(angle)
			place.translate(-size / 2, -size / 2)
			path.addPath(place.map(vector.painterPath(size)))
			lastX = x
			continue
		if not text:
			continue
		font = font or QFont(QApplication.font())
		font.setPixelSize(max(int(round(size)), 1))
		box = QFontMetricsF(font).boundingRect(text)
		# A peak keeps the offset's side (negative is above); a trough takes the other.
		below = -1 if (config.get('only') and way > 0) else 1
		y = rowY if rowY is not None else float(np.interp(t, times, ys)) + below * config['offset'] * size
		if angle is None:
			path.addText(QPointF(x - box.center().x(), y - box.center().y()), font, text)
		else:
			glyph = QPainterPath()
			glyph.addText(QPointF(-box.center().x(), -box.center().y()), font, text)
			path.addPath(QTransform().translate(x, y).rotate(angle).map(glyph))
		lastX = x
	return path


# Section StripPlot
class StripPlot(LinePlot):
	"""A row of marks and no line: `plot: {type: strip, pins: {key: environment.condition.icon}}`.

	It is a line plot that draws only its pins, all at one height (`pins.at`, default the middle of
	its figure), so a string key (a condition, a phase) reads as a timeline along the time axis.
	The plot's own key sets the time span and nothing else: give the strip a figure of its own and
	any numeric key that covers the window, such as the temperature.
	"""
	displayType = DisplayType.StripPlot
	_rowAt = 0.5
	_drawsLine = False


# Section FilledPlot
class FilledPlot(Plot):
	"""Base of the plots drawn as filled shapes cut from the samples (bars, violins).

	A subclass says how by overriding `_shapes`, which turns the samples, already mapped to figure pixels,
	into one path whose first element sits on the left edge (the item is placed from it, see updateScale).
	Colour, gradient (value against height), `opacity` and `glow` work as on a line; `weight`, `dash` and
	`cap` are line settings and do nothing here.
	"""
	wantsRawData = True

	_barWidth: float = 0.8
	_barPixels: float = 1.0
	#: Separate shapes throw a shadow; a broad area or band is a tint on the sky and throws none.
	_castsShadow: bool = False

	def __init__(self, *args, **kwargs):
		self._dashPattern = None
		super().__init__(*args, **kwargs)

	@StateProperty(key='width', default=0.8, after=Plot.updateAppearance)
	def barWidth(self) -> float:
		return self._barWidth

	@barWidth.setter
	def barWidth(self, value: float):
		self._barWidth = value
		self._pathDirty = True

	@barWidth.decode
	def barWidth(value) -> float:
		"""The share of each slot the shape fills: `0.8` or `80%`."""
		if isinstance(value, str):
			value = float(value.strip().removesuffix('%')) / (100 if value.strip().endswith('%') else 1)
		return clamp(float(value), 0.05, 1.0)

	@barWidth.encode
	def barWidth(value: float) -> float:
		return round(value, 3)

	@property
	def weight_px(self) -> float:
		# The glow and the pen width the base class hands the painter stand for the shape's thickness.
		return self._barPixels

	@property
	def img_padding(self) -> QSize:
		pad = 2.0
		if (glow := self.glow) is not None:
			pad += 2 * glow.reach_px(self._barPixels, filled=True)
		if self._castsShadow:
			pad = max(pad, 2 * shadows.castRoom(self._barPixels, *BAR_SHADOW[:2]))
		return QSize(int(pad) + 1, int(pad) + 1) * self.scene().view.devicePixelRatio()

	@property
	def expected_size(self) -> QSize:
		return QSizeF(self.mapped_path.boundingRect().width(), self.figure.height()).toSize()

	def _updatePath(self):
		# Points only: where each sample sits in the figure. The shapes are cut from them once mapped to pixels.
		path = self._normalPath
		path.clear()
		for i, value in enumerate(self.data.plotValues):
			path.moveTo(value) if not i else path.lineTo(value)

	@property
	def mapped_path(self):
		if self._normalPath.elementCount() == 0 and self.data.timeseries:
			self._updatePath()
		points = self.data.combinedTransform.map(self._normalPath)
		count = points.elementCount()
		xs = np.array([points.elementAt(i).x for i in range(count)])
		ys = np.array([points.elementAt(i).y for i in range(count)])
		path = self._shapes(xs, ys)
		path.setFillRule(Qt.WindingFill)
		return path

	def _slotPixels(self, xs: np.ndarray) -> float:
		"""The width of one sample's slot: the usual gap between samples, or an hour for a lone one."""
		slot = float(np.median(np.diff(xs))) if len(xs) > 1 else 3600 * self.figure.graph.pixelsPerSecond
		return max(slot, 1.0)

	def _shapes(self, xs: np.ndarray, ys: np.ndarray) -> QPainterPath:
		raise NotImplementedError

	def _onePerSlot(self, xs: np.ndarray, ys: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
		"""Samples folded to one per slot of the series' own grid.

		A current observation lands between the hourly forecast samples; drawn as it is, it would
		be a stray bar crowding its neighbour. The slots follow the usual gap between samples and the
		phase most of them share, and a slot keeps the sample closest to its centre.
		"""
		times = self.data.data[0]
		if len(times) != len(xs) or len(times) < 3:
			return xs, ys
		step = float(np.median(np.diff(times)))
		if step <= 0:
			return xs, ys
		phase = float(np.median(times % step))
		slots = np.round((times - phase) / step).astype(np.int64)
		distance = np.abs(times - (slots * step + phase))
		keep = np.zeros(len(times), dtype=bool)
		for slot in np.unique(slots):
			inSlot = np.flatnonzero(slots == slot)
			keep[inSlot[np.argmin(distance[inSlot])]] = True
		return xs[keep], ys[keep]

	def _fix_shape(self) -> QPainterPath:
		# Filled shapes are their own hit area.
		return QPainterPath(self.translated_mapped_path)

	def _render_paint(self, size: QSize, dpr: float, pen: QPen, path: QPainterPath, glow=None, extras=None) -> QImage:
		# Painter worker: plain values in, QImage out (see Plot._render_paint).
		img = QImage(size, QImage.Format.Format_ARGB32_Premultiplied)
		img.setDevicePixelRatio(dpr)
		img.fill(Qt.transparent)
		painter = EffectPainter(img)
		painter.setRenderHint(QPainter.RenderHint.Antialiasing)
		if (cast := (extras or {}).get('cast')) is not None:
			shadows.paintCast(painter, path, cast, dpr, seeThrough=True)
		brush = pen.brush()
		paintGlow(painter, path, brush, pen.widthF(), glow)
		painter.setPen(Qt.NoPen)
		painter.setBrush(brush)
		painter.drawPath(path)
		if (labels := (extras or {}).get('labels')) is not None:
			painter.setBrush(extras.get('labelColor') or brush)
			painter.drawPath(labels)
		painter.end()
		return img


class BasedPlot(FilledPlot):
	"""A filled plot that rises from a baseline value (`base`), which the axis is held to reach."""
	_base: float = 0.0

	@StateProperty(default=0.0, after=Plot.updateAppearance)
	def base(self) -> float:
		return self._base

	@base.setter
	def base(self, value: float):
		self._base = value
		self.data.figure.dataValueRange.emitChanged()

	@base.decode
	def base(value) -> float:
		"""The value the bars rise from (in the data's own unit). Held inside the axis range."""
		return float(value)

	def valueAnchor(self) -> float:
		return self._base

	def _baselineY(self) -> float:
		axis = self.figure.dataValueRange
		low, high = axis.min, axis.max
		share = (clamp(self._base, low, high) - low) / (high - low)
		return self.figure.figureTransform.map(QPointF(0, share)).y()


# Section BarPlot
class BarPlot(BasedPlot):
	"""Filled bars, one per source sample, rising from a baseline: `plot: {type: bar}`."""
	displayType = DisplayType.BarPlot

	_radius: float = 0.2
	_align: str = 'center'
	_castsShadow = True

	@StateProperty(default=0.2, after=Plot.updateAppearance)
	def radius(self) -> float:
		return self._radius

	@radius.setter
	def radius(self, value: float):
		self._radius = value

	@radius.decode
	def radius(value) -> float:
		"""How round the tip is, as a share of the bar's width: 0 square, 0.5 a full half-circle."""
		return clamp(float(value), 0.0, 0.5)

	@radius.encode
	def radius(value: float) -> float:
		return round(value, 3)

	_peakLabels: Optional[dict] = None
	_marks: tuple = ()
	_markOrigin: float = 0.0

	@StateProperty(key='peak-labels', default=None, after=Plot.updateAppearance)
	def peakLabels(self) -> Optional[dict]:
		return self._peakLabels

	@peakLabels.setter
	def peakLabels(self, value: Optional[dict]):
		self._peakLabels = value
		self._pathDirty = True

	@peakLabels.decode
	def peakLabels(value) -> Optional[dict]:
		"""A small number over each bar that stands out: `true`, or `{size: 3mm, precision: 2, prominence: 0.2, min: 0.15, offset: 0.25, color}`.

		A peak is a bar higher than both sides by `prominence` of the axis, and at least `min` of the axis tall; `precision`
		is the decimals of the value, in the data's own unit; `offset` is the gap above the bar in sizes.
		"""
		if value in (None, False):
			return None
		value = {} if value is True else dict(value)
		return {
			'size': value.get('size', '3mm'), 'precision': int(value.get('precision', 2)),
			'prominence': clamp(float(value.get('prominence', 0.2)), 0.01, 1.0), 'min': clamp(float(value.get('min', 0.15)), 0.0, 1.0),
			'offset': float(value.get('offset', 0.25)), 'color': value.get('color'),
		}

	@peakLabels.encode
	def peakLabels(value: Optional[dict]) -> Optional[dict]:
		return value

	def _renderExtras(self, path: QPainterPath) -> dict:
		extras = {'cast': self._sunCast(self._barPixels, *BAR_SHADOW)}
		if self._peakLabels is None or not self._marks:
			return extras
		config = self._peakLabels
		size = pinSizePx({'size': config['size']}, getDPI(self.scene().view.screen()))
		font = QFont(QApplication.font())
		font.setPixelSize(max(int(round(size)), 1))
		font.setWeight(QFont.Weight.DemiBold)
		metrics = QFontMetricsF(font)
		dx = path.elementAt(0).x - self._markOrigin
		dy = self.img_padding.height() / 2
		labels = QPainterPath()
		for x, y, value in self._marks:
			text = f"{value:.{config['precision']}f}"
			labels.addText(QPointF(x + dx - metrics.horizontalAdvance(text) / 2, y + dy - config['offset'] * size - metrics.descent()), font, text)
		extras['labels'] = labels
		if config.get('color'):
			extras['labelColor'] = Color.decode(config['color']).QColor
		return extras

	def _labelRoom(self) -> float:
		"""Pixels kept clear above the tallest bar for its label, so the figure's own space holds it."""
		if self._peakLabels is None:
			return 0.0
		return pinSizePx({'size': self._peakLabels['size']}, getDPI(self.scene().view.screen())) * (1.25 + self._peakLabels['offset'])

	def _findMarks(self, xs: np.ndarray, ys: np.ndarray, base: float, top: float, bottom: float, centre: float, squeeze: float = 1.0) -> tuple:
		"""`(x, tip y, value)` for each bar that stands out, from the unclipped pixel heights (`squeeze` is how far the bars were shortened)."""
		config = self._peakLabels
		if config is None or len(ys) < 1 or bottom <= top:
			return ()
		axis = self.figure.dataValueRange
		span = bottom - top
		from scipy.signal import find_peaks

		height = base - np.asarray(ys, dtype=float)
		found, _ = find_peaks(np.concatenate(([0.0], height, [0.0])), prominence=config['prominence'] * span)
		marks = []
		for i in found:
			i -= 1
			if not 0 <= i < len(xs) or height[i] < config['min'] * span:
				continue
			value = axis.min + (bottom - ys[i]) / span * (axis.max - axis.min)
			if round(value, config['precision']) == 0:
				continue
			marks.append((float(xs[i]) + centre, float(base - height[i] * squeeze), float(value)))
		return tuple(marks)

	@StateProperty(default='center', after=Plot.updateAppearance)
	def align(self) -> str:
		return self._align

	@align.setter
	def align(self, value: str):
		self._align = value

	@align.decode
	def align(value: str) -> str:
		"""Where a sample's slot sits against its timestamp: `center`, `start` (the hour that begins at it) or `end` (the hour that ended)."""
		value = str(value).strip().lower()
		if value not in ('center', 'start', 'end'):
			raise ValueError(f'bar align must be center, start or end, not {value!r}')
		return value

	def _foldHours(self, times, *columns: np.ndarray):
		"""`(hours, [mean of each column per hour])` for a series with finer-than-hourly samples, else None.

		History arrives as per-minute and realtime rows, the forecast as hourly ones. A sample that has finer
		neighbours falls in the clock hour it was taken in; a sample on the hourly grid belongs to the hour `align`
		says (`end`: the hour that ended at it). Where an hour holds both, only the fine samples count: they are the
		readings, and the forecast rows beside them (another source's, often another model) are not averaged in.
		"""
		times = np.asarray(times, dtype=float)
		if len(times) < 3:
			return None
		gaps = np.diff(times)
		if not np.any(gaps > 0) or float(np.median(gaps[gaps > 0])) >= 2700:
			return None
		# the neighbour is the nearest *other* moment: two sources' rows at one stamp are not finer samples
		moments = np.unique(times)
		spacing = np.diff(moments)
		before = np.concatenate(([np.inf], spacing))
		after = np.concatenate((spacing, [np.inf]))
		nearest = np.minimum(before, after)
		fine = nearest[np.searchsorted(moments, times)] < 2700
		hour = np.floor(times / 3600)
		coarse = ~fine
		if self._align == 'end':
			hour[coarse] = np.ceil(times[coarse] / 3600) - 1
		elif self._align == 'center':
			hour[coarse] = np.round(times[coarse] / 3600 - 0.5)
		hours = np.unique(hour)
		keep = np.zeros(len(times), dtype=bool)
		for h in hours:
			inHour = hour == h
			finer = inHour & fine
			keep |= finer if finer.any() else inHour
		means = [np.array([column[keep & (hour == h)].mean() for h in hours]) for column in columns]
		return hours, means

	def _hourly(self, xs: np.ndarray, ys: np.ndarray) -> tuple[np.ndarray, np.ndarray, float] | None:
		"""Finer-than-hourly samples as one bar for each clock hour: `(centres, pixel heights, slot width)`.

		Drawn as they are, the median gap between samples is a few minutes, so the past is a wall of slivers and
		the hourly forecast beside it needles. None when the series has no such fine samples, so a plain hourly
		series is drawn as before.
		"""
		times = self.data.data[0]
		if len(times) != len(xs) or len(times) < 3:
			return None
		times = np.asarray(times, dtype=float)
		span = times[-1] - times[0]
		if span <= 0 or (folded := self._foldHours(times, ys)) is None:
			return None
		hours, (means,) = folded
		pps = (xs[-1] - xs[0]) / span
		return xs[0] + (hours * 3600 + 1800 - times[0]) * pps, means, 3600 * pps

	def valueExtent(self) -> tuple[float, float] | None:
		"""The least and most the bars reach in the data's unit, so the axis fits the hours drawn and not each minute."""
		values = np.asarray(self.data.data[1], dtype=float)
		if (folded := self._foldHours(self.data.data[0], values)) is None:
			return None
		return float(folded[1][0].min()), float(folded[1][0].max())

	def _shapes(self, xs: np.ndarray, ys: np.ndarray) -> QPainterPath:
		path = QPainterPath()
		if not len(xs):
			return path
		align = self._align
		if (hourly := self._hourly(xs, ys)) is not None:
			xs, ys, slot = hourly
			align = 'center'  # the bins are already the hours they cover
		else:
			xs, ys = self._onePerSlot(xs, ys)
			slot = self._slotPixels(xs)
		base = self._baselineY()
		# A bar never leaves its figure: rain heavier than the axis reaches stops at the top.
		edges = [self.figure.figureTransform.map(QPointF(0, share)).y() for share in (0.0, 1.0)]
		top, bottom = min(edges), max(edges)
		width = max(slot * self._barWidth, 1.0)
		self._barPixels = width
		slotLeft = {'center': -slot / 2, 'start': 0.0, 'end': -slot}[align]
		inset = slotLeft + (slot - width) / 2
		squeeze = 1.0
		if self._peakLabels is not None and bottom > top:
			# the bars give up the room their labels need, so the figure's own space holds them
			squeeze = max((bottom - top - self._labelRoom()) / (bottom - top), 0.3)
		self._marks = self._findMarks(xs, ys, base, top, bottom, slotLeft + slot / 2, squeeze)
		ys = np.clip(base + (ys - base) * squeeze, top, bottom)

		path.moveTo(xs[0] + inset, base)
		for x, y in zip(xs, ys):
			left = x + inset
			rise = y - base
			if abs(rise) < 1e-6:
				continue
			if abs(rise) < 1:
				y = base + (1 if rise > 0 else -1)
			tip = -1 if y < base else 1
			r = min(self._radius * width, abs(y - base) / 2)
			path.moveTo(left, base)
			path.lineTo(left, y - tip * r)
			path.quadTo(left, y, left + r, y)
			path.lineTo(left + width - r, y)
			path.quadTo(left + width, y, left + width, y - tip * r)
			path.lineTo(left + width, base)
			path.closeSubpath()
		# Qt folds the leading moveTo into the first bar's, so the item is placed from that element.
		self._markOrigin = float(path.elementAt(0).x) if path.elementCount() else 0.0
		return path


# Section AreaPlot
class AreaPlot(BasedPlot):
	"""The line's shape filled down (or up) to a baseline: `plot: {type: area}`.

	Straight between samples. Like a bar plot it keeps one sample for each slot, so a current reading
	between two forecast hours does not spike the edge. `base` is the value the fill reaches (default 0,
	held inside the axis range), so a temperature area with `base: 50` fills from fifty. The plot's
	gradient (value against height), colour, `opacity` and `glow` work as on a line.
	"""
	displayType = DisplayType.AreaPlot

	def _shapes(self, xs: np.ndarray, ys: np.ndarray) -> QPainterPath:
		path = QPainterPath()
		if not len(xs):
			return path
		xs, ys = self._onePerSlot(xs, ys)
		base = self._baselineY()
		self._barPixels = 1.0
		path.moveTo(xs[0], base)
		for x, y in zip(xs, ys):
			path.lineTo(x, y)
		path.lineTo(xs[-1], base)
		path.closeSubpath()
		return path


# Section BandPlot
class BandPlot(FilledPlot):
	"""The space between this series and another on the same figure: `plot: {type: band, to: <key>}`.

	Put it on the upper (or lower) of the two keys and name the other in `to`, a key as written under
	`figures:` (or its tail, `wind.speed.speed`). The other series is read at this one's sample times, so
	the two need not share a grid. A gust band is `environment.wind.speed.gust` with
	`to: environment.wind.speed.speed`. Straight between samples, one sample for each slot. The axis spans
	both series. Colour, gradient, `opacity` and `glow` work as on a line. With no `to`, or none that
	matches a series with data, nothing is drawn.
	"""
	displayType = DisplayType.BandPlot

	_to: str | None = None

	@StateProperty(default=None, after=Plot.updateAppearance)
	def to(self) -> str | None:
		return self._to

	@to.setter
	def to(self, value: str | None):
		self._to = value
		self._pathDirty = True

	@to.decode
	def to(value) -> str | None:
		"""The key of the series the band reaches, as written under `figures:`."""
		return None if value is None else str(value).strip()

	def _partner(self):
		if not self._to:
			return None
		wanted = self._to.lower()
		for item in self.figure.plotData:
			if item is self.data or not item.hasData:
				continue
			name = str(item.key).lower()
			if name == wanted or name.endswith('.' + wanted) or wanted.endswith('.' + name):
				return item
		return None

	def _partnerPixels(self, partner, xs: np.ndarray) -> np.ndarray | None:
		path = QPainterPath()
		for i, value in enumerate(partner.plotValues):
			path.moveTo(value) if not i else path.lineTo(value)
		points = partner.combinedTransform.map(path)
		count = points.elementCount()
		if count < 2:
			return None
		px = np.array([points.elementAt(i).x for i in range(count)])
		py = np.array([points.elementAt(i).y for i in range(count)])
		return np.interp(xs, px, py)

	def _shapes(self, xs: np.ndarray, ys: np.ndarray) -> QPainterPath:
		path = QPainterPath()
		partner = self._partner()
		if not len(xs) or partner is None:
			return path
		xs, ys = self._onePerSlot(xs, ys)
		other = self._partnerPixels(partner, xs)
		if other is None:
			return path
		self._barPixels = 1.0
		path.moveTo(xs[0], ys[0])
		for x, y in zip(xs, ys):
			path.lineTo(x, y)
		for x, y in zip(xs[::-1], other[::-1]):
			path.lineTo(x, y)
		path.closeSubpath()
		return path


# Section ViolinPlot
_DURATION_UNITS = {'s': 1, 'sec': 1, 'm': 60, 'min': 60, 'h': 3600, 'hr': 3600, 'd': 86400, 'w': 604800}


class ViolinPlot(FilledPlot):
	"""One violin per time bucket: the spread of the readings inside it, `plot: {type: violin, bucket: 1h}`.

	Each bucket's samples become a mirrored density outline, widest where readings cluster. It needs
	several samples per bucket (a sensor logging every few minutes, not an hourly forecast); a bucket
	with fewer than two draws nothing. Every violin is scaled to fill its own width.
	"""
	displayType = DisplayType.ViolinPlot

	_bucket: float = 3600.0
	_bandwidth: float = 1.0

	@StateProperty(default=3600.0, after=Plot.updateAppearance)
	def bucket(self) -> float:
		return self._bucket

	@bucket.setter
	def bucket(self, value: float):
		self._bucket = value
		self._pathDirty = True

	@bucket.decode
	def bucket(value) -> float:
		"""The time one violin covers: `1h`, `30min`, `1d`. A bare number is hours. Stored as seconds."""
		if isinstance(value, (int, float)):
			seconds = float(value) * 3600
		else:
			match = re.fullmatch(r'\s*([\d.]+)\s*([a-z]*)\s*', str(value).lower())
			if match is None or (match[2] and match[2] not in _DURATION_UNITS):
				raise ValueError(f'violin bucket must look like 1h, 30min or 1d, not {value!r}')
			seconds = float(match[1]) * (_DURATION_UNITS[match[2]] if match[2] else 3600)
		if seconds <= 0:
			raise ValueError('violin bucket must be longer than zero')
		return seconds

	@bucket.encode
	def bucket(value: float) -> str:
		return f'{value / 3600:g}h'

	@StateProperty(default=1.0, after=Plot.updateAppearance)
	def bandwidth(self) -> float:
		return self._bandwidth

	@bandwidth.setter
	def bandwidth(self, value: float):
		self._bandwidth = value

	@bandwidth.decode
	def bandwidth(value) -> float:
		"""How smooth the outline is, as a multiple of the automatic choice: below 1 shows more detail."""
		return clamp(float(value), 0.1, 10.0)

	@bandwidth.encode
	def bandwidth(value: float) -> float:
		return round(value, 3)

	def _shapes(self, xs: np.ndarray, ys: np.ndarray) -> QPainterPath:
		path = QPainterPath()
		if len(xs) < 2:
			return path
		times = self.data.data[0]
		if len(times) != len(xs):
			return path
		pps = (xs[-1] - xs[0]) / (times[-1] - times[0]) if times[-1] > times[0] else self.figure.graph.pixelsPerSecond
		offset = LOCAL_TIMEZONE.utcoffset(datetime.fromtimestamp(times[0])).total_seconds() if self._bucket >= 86400 else 0
		bucketIds = np.floor((times + offset) / self._bucket).astype(np.int64)
		slot = self._bucket * pps
		width = max(slot * self._barWidth, 1.0)
		self._barPixels = width

		shapes = []
		for bucketId in np.unique(bucketIds):
			chosen = bucketIds == bucketId
			if chosen.sum() < 2:
				continue
			centre = xs[0] + ((bucketId * self._bucket - offset) + self._bucket / 2 - times[0]) * pps
			values = ys[chosen]
			spread = float(values.std())
			h = max(1.06 * spread * len(values) ** -0.2 * self._bandwidth, 1.0)
			grid = np.linspace(values.min(), values.max(), 40)
			density = np.exp(-0.5 * ((grid[:, None] - values[None, :]) / h) ** 2).sum(axis=1)
			shapes.append((centre, grid, density / density.max()))
		if not shapes:
			return path
		# The first element marks the left edge. A bare moveTo would be replaced by the next one, and Qt drops a zero-length line, so it gets a hair-long one.
		edge = QPointF(shapes[0][0] - width / 2, float(ys.mean()))
		path.moveTo(edge)
		path.lineTo(edge + QPointF(0.001, 0))
		for centre, grid, density in shapes:
			half = density * width / 2
			path.moveTo(centre + half[0], grid[0])
			for g, d in zip(grid[1:], half[1:]):
				path.lineTo(centre + d, g)
			for g, d in zip(grid[::-1], half[::-1]):
				path.lineTo(centre - d, g)
			path.closeSubpath()
		return path


_PLOT_KINDS = {
	'bar': BarPlot, 'bars': BarPlot, 'barplot': BarPlot, 'bargraph': BarPlot,
	'strip': StripPlot, 'row': StripPlot, 'timeline': StripPlot,
	'area': AreaPlot, 'areas': AreaPlot, 'areaplot': AreaPlot, 'filled': AreaPlot,
	'band': BandPlot, 'bands': BandPlot, 'bandplot': BandPlot, 'range': BandPlot,
	'violin': ViolinPlot, 'violins': ViolinPlot, 'violinplot': ViolinPlot,
}


def plotClassFor(state) -> Type[Plot]:
	"""The plot class a `plot:` mapping asks for through `type`: bars or violins when it says so, a line otherwise."""
	kind = state.get('type') if isinstance(state, Mapping) else None
	if isinstance(kind, Enum):
		kind = kind.value
	if isinstance(kind, str):
		return _PLOT_KINDS.get(kind.strip().lower().replace('-', '').replace('_', ''), LinePlot)
	return LinePlot


# class BackgroundImage(QGraphicsPixmapItem):
#
# 	def __init__(self, parent: 'GraphPanel', data: np.array, *args, **kwargs):
# 		self._data = data
# 		self._parent = parent
# 		super(BackgroundImage, self).__init__(*args, **kwargs)
# 		self.setPixmap(self.backgroundImage())
#
# 	def updateItem(self):
# 		print('update background image')
# 		self.setPixmap(self.backgroundImage())
#
# 	@property
# 	def parent(self):
# 		return self._parent
#
# 	def backgroundImage(self) -> QPixmap:
# 		LightImage = self.image()
# 		img = Image.fromarray(np.uint8(LightImage)).convert('RGBA')
# 		img = img.resize((self.parent.width, self.parent.height))
# 		qim = ImageQt(img)
#
# 	def gen(self, size):
# 		print('gen image')
# 		l = self.parent.height
#
# 		u = int(l*.2)
# 		# up = np.linspace((-np.pi / 2)+2, np.pi * .5, 20)
# 		# y2 = np.linspace(np.pi * .5, np.pi * .5, int(u / 2))
# 		# down = np.linspace(np.pi * .5, np.pi * 1.5, int(u * 2.5))
#
# 		up = np.logspace(.95, 1, 5)
# 		down = np.logspace(1, 0, u, base=10)
#
# 		y = normalize(np.concatenate((up, down)))
# 		x = np.linspace(0, 1, 272)
# 		y2 = np.zeros(size)
# 		y = np.concatenate((y, y2))
# 		return y
#
# 	def image(self):
# 		raw = normalize(self._data)
# 		raw = np.outer(np.ones(len(raw)), raw)
# 		# raw = np.flip(raw)
#
# 		fade = .3
#
# 		# raw = self.solarColorMap(raw)
# 		scale = 1/len(raw)
# 		rr = self.gen(len(raw))
# 		for x in range(0, len(raw)):
# 			raw[x] = raw[x]*rr[x]
# 		# if x < len(raw) * .1:
# 		# 	raw[x] *= scale * x *10
# 		# if x < len(raw) * fade:
# 		# 	raw[x] *= 1 - (scale * x) * (1/fade)
# 		# else:
# 		# 	raw[x] = 0
#
# 		opacity = .9
# 		raw *= 255*opacity
# 		raw = raw.astype(np.uint8)
#
# 		return raw

@runtime_checkable
class LinePlotGraphItem(GraphItem, Protocol):


	@property
	@abstractmethod
	def graphic(self) -> LinePlot:
		...


class GraphAnnotationText(AnnotationText):
	labelGroup: 'GraphAnnotationLabels'

	def __init__(self, *args, **kwargs):
		super(GraphAnnotationText, self).__init__(*args, **kwargs)
		self.setOpacity(getattr(self.labelGroup, 'opacity', 1))
		self.setFlag(QGraphicsItem.ItemSendsGeometryChanges)
		self.setFlag(QGraphicsItem.ItemSendsScenePositionChanges)

	@property
	def graphSurface(self) -> 'GraphPanel':
		return self.labelGroup.graph

	# !TODO: Reimplement keeping text in containing rect
	def itemChange(self, change, value):
		if change is QGraphicsItem.ItemScenePositionHasChanged:
			# Shrink and fade out as the item moves out of view
			opacity = getattr(self.labelGroup, 'opacity', 1)
			sRect = self.mapRectToScene(self.boundingRect())
			grRect = self.graphSurface.mapRectToScene(self.graphSurface.containingRect)
			if not grRect.contains(sRect):
				if grRect.contains(sRect.center()):
					subRect = grRect.intersected(sRect)
					relativePos = subRect.center() - sRect.center()
					if relativePos.x() > 0:
						diff = subRect.topLeft() - sRect.topLeft()
					else:
						diff = subRect.topRight() - sRect.topRight()
					fract = abs(diff.x()) / ((sRect.width() / 2) or diff.x() or 100)
					self.setScale(1 - fract * 0.5)
					self.setOpacity((1 - fract) * opacity)

			else:
				self.setScale(1)
				self.setOpacity(opacity)
		return QGraphicsItem.itemChange(self, change, value)


# Section Annotation Labels


class GraphAnnotationLabels(AnnotationLabels):
	graph: 'GraphPanel'

	def pre_init(self, source, surface, **kwargs) -> dict:
		# Find the graph panel
		graph = surface
		while graph is not None and not isinstance(graph, GraphPanel):
			graph = graph.parentItem()
		self.graph = graph
		return super(GraphAnnotationLabels, self).pre_init(source, surface, **kwargs)


# Section Plot Label
class PlotLabel(GraphAnnotationText):
	_scaleSelection: ClassVar[Callable[[Iterable], Any]] = min

	def __init__(self, **kwargs):
		self.__x, self.__y = 0, 0
		super(PlotLabel, self).__init__(**kwargs)
		self.setFlag(QGraphicsItem.ItemSendsGeometryChanges, True)
		if self.labelGroup.figure.parent.shadow:
			self.setTextEffect(parseTextEffect(LABEL_SHADOW))

	@AnnotationText.value.setter
	def value(self, value):
		AnnotationText.value.fset(self, value)
		if value is not None:
			try:
				self.setToolTip(f'{value.timestamp:%x %X} {value.value:.5g}')
			except Exception as e:
				log.error(e)

	@property
	def text(self) -> str:
		return str(self.value)

	@property
	def offset_px(self) -> float:
		vertical = self.alignment.vertical
		y = 0
		if vertical.isBottom:
			# is peak
			y -= self.labelGroup.offset_px + (self.labelGroup.source.graphic.pen().widthF() * 0.25)
		else:
			# is valley
			y += self.labelGroup.offset_px + (self.labelGroup.source.graphic.pen().widthF() * 0.25)
		return y

	@property
	def y(self) -> float:
		return self.__y + self.offset_px

	@y.setter
	def y(self, value: float):
		self.__y = value

	@property
	def x(self):
		return self.__x

	@x.setter
	def x(self, value: float):
		self.__x = value

	@property
	def position(self) -> QPointF:
		return QPointF(self.x, self.y)

	def _debug_paint(self, painter, option, widget):
		self._normal_paint(painter, option, widget)
		pos = QPointF(0, self.offset_px)
		addCrosshair(painter, pos=pos, color=Qt.green)

	@position.setter
	def position(self, value):
		if isinstance(value, (QPointF, QPoint)):
			value = value.toTuple()
		self.__x, self.__y = value
		self.setPos(self.x, self.y)

	@property
	def timestamp(self):
		return getattr(self._value, 'timestamp', None) or now()

	def itemChange(self, change, value):
		if change is QGraphicsItem.ItemPositionChange:
			current = self.pos()
			path = self.mapToScene(self.path()).translated(*(value - current).toTuple())
			graph_margins_path = self.labelGroup.graph.scene_margin_path
			diff = path - graph_margins_path
			diff_rect = diff.boundingRect()
			if diff_rect.height():
				if diff_rect.center().y() > graph_margins_path.boundingRect().center().y():
					value.setY(value.y() - diff_rect.height())
				else:
					value.setY(value.y() + diff_rect.height())

		return super(PlotLabel, self).itemChange(change, value)


# Section Plot Labels
class PlotLabels(GraphAnnotationLabels[PlotLabel]):
	# TODO: While saving a without plugins loaded, the labels are not saved.
	"""
	Loaded file had:
	labels:
    enabled: true
    opacity: 100%
    height: 60px
  saved file had:
  completely removed
	"""

	source: GraphItemData
	surface: Surface
	isPeaks: bool = True
	labelInterval: int | timedelta
	data: Sequence[TimeAwareValue] = None
	peaks: Optional[List[TimeAwareValue]] = None
	troughs: Optional[List[TimeAwareValue]] = None

	waiting_for_data: bool = True
	update_task: Worker = None

	__xValues: list[float] | None = None  # Normalized x _values (0-1)
	__yValues: list[float] | None = None  # Normalized y _values (0-1)

	__defaults__: dict = {
		'height':  Centimeter(1),
		'enabled': False,
		'offset':  Size.Height(5, absolute=True),
	}

	def __init__(self, peaksTroughs: bool = True, **state):
		self._enabled = True
		self.peaksTroughs = peaksTroughs
		super(PlotLabels, self).__init__(**state)

	def __hash__(self):
		return hash((self.figure, type(self)))

	def __bool__(self):
		return self.enabled

	def __str__(self):
		return f'{type(self).__name__}({self.source!s})'

	@cached_property
	def log_repr(self) -> str:
		return f'GraphItem({self.source.key.name}).labels'

	def post_init(self, **state):
		super(PlotLabels, self).post_init(**state)
		self.surface.setZValue(self.source.figure.zValue() + 100)

	@StateProperty(default=Alignment.default(), allowNone=True)  # , inheritFrom=AnnotationLabels.alignment)
	def alignment(self) -> Alignment:
		pass

	@alignment.condition
	def alignment(self) -> bool:
		return not self.peaksTroughs

	def _intercept_peaks_troughs(self, peaks_troughs: List[TimeAwareValue], callback: Callable = None):
		log.verbose(f'{self.log_repr}: Received peaks and troughs ({(p_len := len([i for i in peaks_troughs if i.isPeak]))} peaks, {len(peaks_troughs) - p_len} troughs)')
		# merged: List = sorted([x for x in chain.from_iterable(zip_longest(peaks, troughs)) if x is not None], key=lambda x: x.timestamp)[1:-1]
		if peaks_troughs:
			peaks_troughs.pop(-1)
		# The first sample is a trough or peak only because nothing sits behind it; a label there is
		# centred on the plot's left edge and half of it is clipped.
		smoothed = self.source.smoothed
		if peaks_troughs and smoothed and peaks_troughs[0].timestamp <= smoothed[0].timestamp:
			peaks_troughs.pop(0)
		self.data = peaks_troughs
		self.waiting_for_data = False
		if callback is not None:
			callback()

	def onDataChange(self, axis: Axis):
		# ! TODO: This could be optimized
		self.waiting_for_data = True

		def continue_on_data_change():
			log.verbose(f'{self.log_repr}: Continuing onDataChange()')
			self.resetAxis(axis)
			self.refresh("Continue onDataChange()")

		log.verbose(f'{self.log_repr}: Data changed, requesting {"peaks and troughs" if self.peaksTroughs else "labels"}')
		continue_ = partial(self._intercept_peaks_troughs, callback=continue_on_data_change)
		self.update_task = self.source.refreshPeaksAndTroughs(continue_)

	def onAxisTransform(self, axis: Axis):
		log.verbose(f'{self.log_repr}: {axis!r} changed')
		self.resetAxis(axis)
		if self.data is None:
			try:
				if self.update_task.status is Worker.Status.Running:
					self.update_task.signals.finished.connect(partial(self.onAxisTransform, axis))
			except AttributeError:
				pass
			return
		self.quickRefresh()

	def refresh(self, reason: str = None):
		log.verbose(f'{self.log_repr}: Refreshing labels {reason if reason else ""}')
		if self.enabled:
			start = perf_counter()
			if self.source.hasData and self.peaksTroughs:
				positions = self.value_points
				data = self.data
				if not len(positions) == len(data) == len(self):
					if len(self) != len(data):
						self.resize(len(data))
					if len(data) != len(positions):
						self.resetAxis(Axis.Both)
						self.normalizeValues()
						positions = self.value_points
				for label, value, pos in zip_longest(self, data, positions):
					label.value = value
					label.alignment = AlignmentFlag.Bottom if value.isPeak else AlignmentFlag.Top
					label.position = pos
				log.verbose(f'{self.log_repr}: Refresh Done taking {perf_counter() - start:.3f}s', verbosity=4)
			elif not self.source.hasData:
				return
			else:
				raise NotImplementedError
		else:
			if self:
				self.resize(0)

	def threaded_refresh(self) -> Worker:
		return run_in_thread(self.refresh)

	def quickRefresh(self):
		log.verbose(f'{self.log_repr}: Quick refresh')
		positions = self.value_points
		self.normalizeValues()
		data = self.data
		if len(data) != len(self):
			self.resize(len(positions))

		try:
			for label, value, pos in zip_longest(self, data, positions):
				label.value = value
				label.position = pos
		except AttributeError as e:
			if len(data) == len(self) == len(positions):
				raise e
			else:
				self.threaded_refresh()

	def labelFactory(self, **kwargs):
		return PlotLabel(labelGroup=self, data=self, **kwargs)

	@property
	def figure(self) -> 'Figure':
		return self.source.figure

	@property
	def plot(self) -> LinePlot:
		return self.source.graphic

	def normalizeValues(self):
		# start with assuming neither axis needs to be normalized
		kwargs = {'axis': Axis.Neither}
		if self.__xValues is None:  # if x _values are already normalized, add Axis.X to axis
			kwargs['axis'] |= Axis.X
		if self.__yValues is None:  # if y _values are already normalized, add Axis.Y to axis
			kwargs['axis'] |= Axis.Y
		if kwargs['axis']:
			kwargs['values'] = self.data
		x, y = self.source.normalize(**kwargs)
		if x is not None:
			self.__xValues = x
		if y is not None:
			self.__yValues = y
		else:
			pass  # Both axes are already normalized

	def resetAxis(self, axis: Axis.Both):
		if axis & Axis.X:
			self.__xValues = None
		if axis & Axis.Y:
			self.__yValues = None
		if axis:
			self.normalizeValues()

	@property
	def normalizedX(self):
		if self.__xValues is None:
			self.normalizeValues()
		return self.__xValues

	@property
	def normalizedY(self):
		if self.__yValues is None:
			self.normalizeValues()
		return self.__yValues

	@property
	def polygon(self):
		return QPolygonF([QPointF(*i) for i in zip(self.normalizedX, self.normalizedY)])

	@property
	def values(self):
		return [i.value for i in (self.data if self.data is not None else ())]

	@property
	def value_points(self) -> QPolygonF:
		return self.source.combinedTransform.map(self.polygon)

	def isVisible(self):
		return any(i.isVisible() for i in self)


# Section TimeStampGenerator
class TimestampGenerator:
	__timeframe: TimeFrameWindow
	__current: datetime

	def __init__(
		self,
		graph: "GraphPanel",
		filterFunc: Callable[[datetime], bool] = None,
		interval: timedelta = None,
	):
		self.__graph = graph
		self.__timeframe = graph.timeframe
		self.__filter = filterFunc

		if interval is None:
			interval = timedelta(hours=1)
		self.__interval = abs(interval)

		self.__timeframe.changed.connect(self.__onTimeframeChange)
		self.__current = self.start - self.__interval

	def __onTimeframeChange(self):
		try:
			delattr(self, 'start')
		except AttributeError:
			pass

		try:
			delattr(self, 'end')
		except AttributeError:
			pass

		self.__current = self.start - self.__interval

	def setInterval(self, interval: timedelta):
		self.__interval = interval
		try:
			delattr(self, '_replace')
		except AttributeError:
			pass
		self.__onTimeframeChange()

	def setFilter(self, filterFunc: Callable[[datetime], bool]):
		self.__filter = filterFunc

	@cached_property
	def _replace(self) -> dict:
		replace = {'microsecond': 0}
		interval = self.__interval
		if interval >= timedelta(minutes=1):
			replace['second'] = 0
		if interval >= timedelta(hours=1):
			replace['minute'] = 0
		if interval >= timedelta(hours=1):
			replace['hour'] = 0
		return replace

	@cached_property
	def start(self) -> datetime:
		start = self.__timeframe.historicalStart.replace(**self._replace)
		start -= self.__interval
		return start

	@cached_property
	def end(self) -> datetime:
		contentsEnd = self.__graph.contentsMaxTime
		end = contentsEnd.replace(**self._replace)
		while end < contentsEnd:
			end += self.__interval or timedelta(hours=1)
		return end

	@property
	def current(self) -> datetime:
		return self.__current

	def reset(self):
		clearCacheAttr(self, 'start', 'end', '_replace')
		self.__current = self.start - self.__interval

	def __iter__(self):
		return self

	def __len__(self) -> int:
		# A window that ends before it starts holds no labels. `abs()` here once counted
		# it as a full one, and a clock split between the frozen and the wall time asked
		# for eleven thousand hour labels, one graphics item each.
		return max(int((self.end - self.start) / self.__interval), 0)

	def __next__(self) -> datetime:
		if self.__current > self.end:
			raise StopIteration
		self.__current += self.__interval
		if self.__filter is not None and not self.__filter(self.__current):
			return self.__next__()
		return self.__current

	def __getitem__(self, key):
		if isinstance(key, int):
			return self.start + key * self.__interval
		elif isinstance(key, slice):
			return [self[i] for i in range(key.start, key.stop, key.step)]
		else:
			raise TypeError("TimestampGenerator indices must be integers or slices")

	def __contains__(self, item: datetime) -> bool:
		if isinstance(item, datetime):
			return self.start <= item < self.end
		if isinstance(item, timedelta):
			item = self.start + item
			return self.start <= item < self.end


# Section TimeMarkers
class TimeMarkers(QGraphicsRectItem, Stateful, tag=...):

	_spacing = Size.Width(Length.Centimeter(2), absolute=True)

	def __init__(self, parent):
		self.time = time()
		self.graph = parent.graph
		self.pens = {}
		super(TimeMarkers, self).__init__()
		self.setParentItem(parent)
		self.prep_init(stateful_parent=parent.graph, stateful_key='lines')
		self.state = self.add_defaults_to_state({})
		self.parentItem().parentItem().parentItem().signals.resized.connect(self.updateRect)
		self.parentItem().parentItem().graph.timeframe.connectItem(self.onAxisChange)
		self.parentItem().parentItem().graph.axisTransformed.connectSlot(self.onAxisChange)
		self.setOpacity(0.2)
		self.setZValue(-100)

	def __hash__(self):
		return QGraphicsRectItem.__hash__(self)

	def refresh(self):
		if self.scene() is None:
			return  # the graph was taken off the dashboard, and a timer of it still fired
		self.updatePens()
		targetWidth = self.spacing_px
		for group in self.lines.values():
			periodWidth = group.period * self.parentItem().graph.pixelsPerHour
			group.setVisible(periodWidth >= targetWidth)
			group.updateLines()

	@StateProperty(key='enabled', default=True)
	def enabled(self) -> bool:
		return self.isEnabled() and self.isVisible()

	@enabled.setter
	def enabled(self, value: bool):
		self.setEnabled(value)
		self.setVisible(value)

	@StateProperty(key='weight', default=1.0, allowNone=False)
	def lineWidth(self) -> float:
		return getattr(self, '_lineWidth', 1.0)

	@lineWidth.setter
	def lineWidth(self, value):
		self._lineWidth = value

	@lineWidth.after
	def lineWidth(self):
		self.updatePens()

	@lineWidth.encode
	def lineWidth(value: float):
		if value > 10:
			return round(value, 2)
		elif value > 1:
			return round(value, 3)
		return round(value, 4)

	@property
	def lineWidth_px(self):
		return getattr(self, '_lineWidth', 1) * self.graph.plotLineWeight() * 0.1

	@StateProperty(key='color', default=Color.text, allowNone=False)
	def color(self) -> Color:
		return self._color

	@color.setter
	def color(self, value: Color):
		self._color = value

	@color.decode
	def color(value: str | dict | Sequence[float | int | str]) -> Color:
		return Color(value)

	@StateProperty(key='spacing', default=_spacing, allowNone=False, after=refresh)
	def spacing(self) -> Size.Width:
		return self._spacing

	@spacing.setter
	def spacing(self, value: Size.Width):
		self._spacing = value

	@spacing.decode
	def spacing(value: str | int | float | Length) -> Size.Width:
		return parseSize(value, default=Length.Centimeter(2), dimension=DimensionType.width)

	@property
	def spacing_px(self) -> float:
		return size_px(self.spacing, relativeTo=self.graph.geometry, dimension=DimensionType.width)

	@StateProperty(key='style', default='dashed', allowNone=False)
	def lineStyle(self) -> str:
		"""`dashed` (heavier for longer periods), or `solid`: every line alike and unbroken."""
		return getattr(self, '_lineStyle', 'dashed')

	@lineStyle.setter
	def lineStyle(self, value: str):
		if value not in ('dashed', 'solid'):
			raise ValueError(f'grid lines are dashed or solid, not {value!r}')
		self._lineStyle = value

	@lineStyle.after
	def lineStyle(self):
		self.updatePens()

	def updatePens(self):
		lineWidth = self.lineWidth_px
		pen = QPen(self.color.QColor, lineWidth)
		pen.setDashPattern([3, 3])
		hour = pen

		lineWidth *= 1.2
		pen = QPen(self.color.QColor, lineWidth)
		pen.setDashPattern([3, 3])
		hour3 = pen

		lineWidth *= 1.2
		pen = QPen(self.color.QColor, lineWidth)
		pen.setDashPattern([3, 3])
		hour6 = pen

		lineWidth *= 1.5
		pen = QPen(self.color.QColor, lineWidth)
		pen.setDashPattern([3, 3])
		hour12 = pen

		lineWidth *= _GOLDEN
		pen = QPen(self.color.QColor, lineWidth)
		# pen.setDashPattern([2, 2])
		hour24 = pen
		self.pens = {
			24: hour24,
			12: hour12,
			6:  hour6,
			3:  hour3,
			1:  hour
		}
		if self.lineStyle == 'solid':
			flat = QPen(self.color.QColor, self.lineWidth_px)
			self.pens = {period: flat for period in self.pens}
			self.setPen(Qt.NoPen)    # this item is a rect: its own default pen would frame the plot

	def onAxisChange(self, axis: Axis):
		if isinstance(axis, Axis) and axis & Axis.X:
			clearCacheAttr(self, 'hours')
			self.updateRect()
			self.refresh()
		elif isinstance(axis, (QRect, QRectF)):
			clearCacheAttr(self, 'hours')
			self.updateRect()
			self.refresh()
		t = QTransform()
		t.translate(self.xOffset(), 0)
		self.setTransform(t)

	def updateRect(self, *args):
		self.setRect(self.parentItem().rect())

	@cached_property
	def lines(self):
		return {
			24: HourLines(self, period=24),
			12: HourLines(self, period=12),
			6:  HourLines(self, period=6),
			3:  HourLines(self, period=3),
			1:  HourLines(self, period=1),
		}

	def xOffset(self):
		dayStart = self.parentItem().graph.timeframe.historicalStart.replace(hour=0, minute=0, second=0, microsecond=0)
		xOffset = (dayStart - self.parentItem().graph.timeframe.start).total_seconds() * self.parentItem().graph.pixelsPerSecond
		return xOffset

	@cached_property
	def hours(self):
		start = self.parentItem().timeStart()
		start = start.replace(hour=0, minute=0, second=0, microsecond=0)
		end = self.parentItem().timeEnd()
		end = end.replace(day=end.day, hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)
		hours = int((end - start).total_seconds() / 3600)
		return hours


class HourLines(QGraphicsItemGroup):

	def __init__(self, parent: TimeMarkers, period: timedelta | int):
		super(HourLines, self).__init__()
		self.setParentItem(parent)
		if isinstance(period, timedelta):
			period = round(period.total_seconds() / 3600)
		self.period = period
		self.setVisible(True)
		self.updateLines()

	@property
	def pen(self):
		return self.parentItem().pens.get(self.period, None) or QPen()

	def updateLines(self):
		self._lines = None
		current = len(self.childItems())
		expected = len(self)
		yMax = self.parentItem().graph.height() + 2
		pen = QPen(self.pen)
		pen.setWidthF(self.pen.widthF() * self.scene().viewScale.x)
		yMin = -2
		if current == expected:
			pass
		if current > expected:
			for item in self.childItems()[expected:]:
				self.removeFromGroup(item)
				# Unparenting alone left these lines as top-level items still in
				# the scene, painting a stale grid; dispose takes them out of it.
				itemLifetime.dispose(item)
			return
		if current < expected:
			for h in self.lines[current:]:
				item = QGraphicsLineItem(self, 1, 1, 2, 2)
				self.addToGroup(item)
		for i, line in zip(self.lines, self.childItems()):
			x = i * self.parentItem().graph.pixelsPerHour
			l = QLineF(x, yMin, x, yMax)
			line.setPen(self.pen)
			line.setLine(l)

	@property
	def lines(self):
		if self._lines is None:
			hourInterval = self.period
			f = self.getFilter(hourInterval)
			self._lines = list(filter(f, range(self.parentItem().hours)))
		return self._lines

	def getFilter(self, hourInterval: int):
		exclude = [i for i in (1, 3, 6, 12, 24) if i > hourInterval]
		return lambda i: i % hourInterval == 0 and not any(i % y == 0 for y in exclude)

	def __len__(self):
		return len(self.lines)


def useHeight(_, *args):
	return args[1]


# Section Timestamp Label
class TimestampLabel(GraphAnnotationText):
	formatID: int
	defaultFormatID = 3
	formatStrings = ['%H:%M:%S.%f', '%H:%M:%S', '%H:%M', f'%-I%p', '%a', '%A', '']
	labelGroup: 'DayAnnotations'
	scaleToFit = False

	def hasCollisions(self, *items):
		t = self.scene().views()[0].transform()
		rects = [t.mapRect(item.sceneBoundingRect()) for item in items]
		# i = self.collidingItems(Qt.IntersectsItemBoundingRect)
		return any(t.mapRect(self.sceneBoundingRect()).intersects(rect) for rect in rects)

	def __init__(self, labelGroup: AnnotationLabels, spread: timedelta, formatID: int = None, format: str = None, **kwargs):
		self.spread: timedelta = spread
		self.graph = labelGroup.graph
		if formatID is None and format is None:
			formatID = self.defaultFormatID
		self.formatID = formatID if formatID is not None else -1
		self.format = format
		super(TimestampLabel, self).__init__(labelGroup=labelGroup, **kwargs)

	@property
	def x(self) -> float:
		return (self.timestamp - now()).total_seconds() * self.graph.pixelsPerSecond

	@property
	def y(self) -> float:
		containingRect = self.containingRect
		match self.labelGroup.position:
			case DisplayPosition.Top:
				return containingRect.top() + self.offset
			case DisplayPosition.Bottom | DisplayPosition.Auto:
				return containingRect.bottom() - self.offset - QFontMetricsF(self.font()).descent() * self.getTextScale()
			case DisplayPosition.Center:
				return containingRect.center().y() + self.offset
			case _:
				return containingRect.bottom() - self.offset

	def updateTransform(self, rect: QRectF = None, *args, **kwargs):
		super(TimestampLabel, self).updateTransform(rect, *args, **kwargs)
		self.setTransform(modifyTransformValues(self.transform(), yTranslate=0))

	@property
	def allowedWidth(self) -> float:
		return self.spread.total_seconds() * self.graph.pixelsPerSecond

	def setZValue(self, z: float) -> None:
		super(Text, self).setZValue(z)

	@property
	def spread(self):
		return getattr(self, '_spread', None) or timedelta(hours=6)

	@spread.setter
	def spread(self, value):
		self._spread = value

	@property
	def alignment(self) -> Alignment:
		return self.labelGroup.alignment

	@alignment.setter
	def alignment(self, value: Alignment):
		pass

	@Text.value.setter
	def value(self, value: datetime):
		if self.spread >= timedelta(days=1):
			value += timedelta(hours=12)
		Text.value.fset(self, value)
		self.refresh()
		self.setPos(self.x, self.y)

	@property
	def timestamp(self):
		return self.value

	@property
	def text(self) -> str:
		if getattr(self.labelGroup, 'relativeTimes', False) and isinstance(v:=self.value, datetime):
			seconds = (v - now()).total_seconds()
			value = Hour(round(seconds / 3600))
			return f'{value:+:shorten=False, plural=True}'
		if self._value:
			value = formatTime(self.format or self.formatStrings[self.formatID], self.value)
			if self.spread < timedelta(days=1):
				value = value.lower()
				if value.endswith(('am', 'pm')):
					value = value[:-1]
			return value
		return ''

	@property
	def formatID(self):
		val = self.__formatID
		if val is None:
			spread = self.spread
			if spread.days > 0:
				val = 4
			else:
				val = 3
		return val

	@formatID.setter
	def formatID(self, value):
		self.__formatID = value

	def resetFormatID(self):
		self.formatID = self.defaultFormatID
		self.displayScale = 1
		self.refresh()

	@property
	def isHourMarker(self):
		return 'h' in self.formatStrings[self.formatID].lower() or 'i' in self.formatStrings[self.formatID].lower()

	@property
	def isDayMarker(self):
		return 'a' in self.formatStrings[self.formatID].lower()


# Section Hour Labels
class HourLabels(AnnotationLabels[TimestampLabel]):
	surface: 'DayAnnotations'
	source: TimestampGenerator
	markerIntervals = [1, 3, 6, 12, 24]
	__spanIndex = 0

	_use_relative_times: bool = False

	__defaults__ = {
		'position': DisplayPosition.Bottom,
		'offset':   Size.Height(-5, absolute=True),
		'height':   Centimeter(0.5),
	}
	_hourFormat: Optional[str] = None

	def __init__(self, surface: 'HourLabels', graph: 'GraphPanel' = None, source: TimestampGenerator = None, **kwargs):
		self.graph = graph
		if graph is not None and source is None:
			source = TimestampGenerator(graph)
		elif graph is None and source is None:
			raise ValueError('Either graph or source must be specified')
		super(HourLabels, self).__init__(surface=surface, source=source, **kwargs)

	@property
	def groupOwner(self):
		return self.graph

	def post_init(self, **state):
		super(HourLabels, self).post_init(**state)
		graph = self.surface.graph
		graph.timeframe.connectItem(self.onDataChange)
		graph.axisTransformed.connectSlot(self.onAxisTransform)

	def _set_fill_brush(self, brushes: Dict[datetime, QBrush]):
		brush = QBrush(self.color.QColor)
		for label in self:
			label.setBrush(brush)

	@property
	def values(self) -> List[datetime]:
		s = self.source
		s.reset()
		return [i for i in s]

	@StateProperty(key='spacingIntervals', default=markerIntervals)
	def ownMarkerIntervals(self) -> List[int]:
		return self.markerIntervals

	@ownMarkerIntervals.setter
	def ownMarkerIntervals(self, value: List[int]):
		self.markerIntervals = value

	@ownMarkerIntervals.encode
	def ownMarkerIntervals(self, value: List[int]) -> str:
		return ', '.join(str(int(v)) for v in value)

	@ownMarkerIntervals.decode
	def ownMarkerIntervals(self, value: str) -> List[int]:
		return list(sorted(int(v) for v in value.split(',')))

	@StateProperty(key='relative-times', default=False)
	def relativeTimes(self) -> bool:
		return self._use_relative_times

	@relativeTimes.setter
	def relativeTimes(self, value: bool):
		self._use_relative_times = value

	@StateProperty(key='format', default=None)
	def hourFormat(self) -> Optional[str]:
		"""A strftime format for the hour labels, e.g. '%H' for a 24-hour clock. Without one they read 6a, 12p."""
		return self._hourFormat

	@hourFormat.setter
	def hourFormat(self, value: Optional[str]):
		self._hourFormat = value
		for label in self:
			label.format = value

	def labelFactory(self, **kwargs):
		kwargs.setdefault('format', self._hourFormat)
		if 'spread' not in kwargs:
			kwargs['spread'] = timedelta(hours=6)
		if 'value' not in kwargs:
			kwargs['value'] = now()
		label = TimestampLabel(labelGroup=self, data=self, **kwargs)
		return label

	def __hash__(self):
		return id(self)

	@Slot(Axis)
	def onDataChange(self, axis: Axis):
		if isinstance(axis, (QRect, QRectF)) or axis & Axis.X:
			self.refresh()

	def onAxisTransform(self, axis: Axis):
		if isinstance(axis, Axis):
			self.refresh()
		else:
			self.refresh()

	@property
	def labelPadding(self) -> float:
		return 1.25

	#: The margin side this label group reserved on the graph, and both vertical margins as they were before: the
	#: side it lays itself out into, and the opposite one it clears. Labels are laid out into the margin they ask
	#: for; a group that is switched off must give that margin back, or a disabled label set keeps stealing a
	#: strip of every plot.
	_reservedMargin: Optional[tuple[str, tuple[object, object]]] = None

	def _releaseMargin(self):
		"""Put back the graph margins this group reserved, if it reserved them."""
		if (reserved := getattr(self, '_reservedMargin', None)) is None:
			return
		side, (own, opposite) = reserved
		self._reservedMargin = None
		other = 'top' if side == 'bottom' else 'bottom'
		setattr(self.graph.margins, side, copy(own))
		setattr(self.graph.margins, other, copy(opposite))

	def _reserveMargin(self, side: str, size: float):
		"""Move the graph's `side` margin out to `size` pixels, and remember both vertical margins as they were."""
		other = 'top' if side == 'bottom' else 'bottom'
		if (reserved := getattr(self, '_reservedMargin', None)) is None:
			previous = (copy(getattr(self.graph.margins, side)), copy(getattr(self.graph.margins, other)))
			self._reservedMargin = (side, previous)
		elif reserved[0] != side:
			# The group moved from one edge to the other: hand the first side back first.
			self._releaseMargin()
			previous = (copy(getattr(self.graph.margins, side)), copy(getattr(self.graph.margins, other)))
			self._reservedMargin = (side, previous)
		setattr(self.graph.margins, 'absolute' + side.capitalize(), size)
		setattr(self.graph.margins, other, 0)

	def refresh(self):
		if not self.enabled:
			for i in self:
				i.hide()
			# Nothing is drawn in the margin: do not measure labels into it and do not reserve it. This
			# used to run anyway, so every graph whose labels were switched off still lost a strip of its
			# plot to them - a fixed ~30 px, which is 41% of a 72 px card sparkline and made a varying
			# series read as a flat line squeezed into the top half (see
			# .tasks/10-wind-mini-graph-flat).
			self._releaseMargin()
			return
		if self.surface.scene() is None:
			return  # the graph was taken off the dashboard, and a timer of it still fired
		if not self:
			spread = timedelta(hours=1)
			s = now().replace(minute=0, second=0, microsecond=0)
			for i in range(24):
				item = self.labelFactory(value=s.replace(hour=i), spread=spread)
				self.append(item)

		scale = min(i.getTextScale() for i in self[:min(len(self), 12)])
		labelWidth = max(i.boundingRect().width() * scale for i in self[:min(len(self), 12)])
		viewScale = self.surface.scene().viewScale
		scale = min(i.scaleSelection(*tuple(viewScale)) for i in self)
		hourPixelWidth = self.surface.graph.pixelsPerHour * viewScale.x
		labelIntervals = np.array(self.markerIntervals) * hourPixelWidth
		labelScreenWidth = labelWidth * scale * self.labelPadding

		# find the closest time interval to the label width
		idx = (np.abs(labelIntervals - labelScreenWidth)).argmin()
		if labelIntervals[idx] < labelScreenWidth:
			idx += 1

		span = self.markerIntervals[min(idx, len(self.markerIntervals) - 1)]
		t = timedelta(hours=span)
		self.source.setInterval(t)
		self.source.reset()

		self.resize(len(self.source))
		self.source.reset()

		r = QPainterPath()

		for label, value in zip(self, self.source):
			label.value = value
			r |= label.mapToScene(label.shape())

		r = self.graph.mapFromScene(r).boundingRect()
		graphRect = self.graph.rect()
		if getattr(self.graph, '_configuredMargins', None) is None:
			# The margins as loaded; what the layout does to them below is not saved.
			self.graph._configuredMargins = tuple(copy(i) for i in self.graph.margins)
		if self.position is DisplayPosition.Bottom:
			bottomMargin = graphRect.bottom() - r.top()
			offset = graphRect.bottom() - r.bottom()
			# The margin this group lays itself into; the opposite one is cleared inside (see `_reserveMargin`).
			self._reserveMargin('bottom', bottomMargin + abs(offset) + 5)
		elif self.position is DisplayPosition.Top:
			topMargin = r.bottom() - graphRect.top()
			offset = r.top() - graphRect.top()
			self._reserveMargin('top', topMargin + abs(offset) + 5)

	@property
	def span(self):
		return self.markerIntervals[self.__spanIndex]

	@property
	def spanIndex(self):
		return self.__spanIndex

	@spanIndex.setter
	def spanIndex(self, value):
		value = int(value)
		value = clamp(value, 0, len(self.markerIntervals) - 1)
		if self.__spanIndex != value:
			self.__spanIndex = value


# Section Day Labels
def _nextMidnight(day: datetime) -> datetime:
	"""The local midnight that ends the calendar day `day` falls in (DST-safe: by date, not by 24 hours)."""
	nextDate = day.date() + timedelta(days=1)
	return day.replace(year=nextDate.year, month=nextDate.month, day=nextDate.day, hour=0, minute=0, second=0, microsecond=0)


def daySpans(start: datetime, end: datetime) -> list[tuple[datetime, datetime, datetime, datetime]]:
	"""Each local calendar day the window [start, end) touches.

	One `(day start, next midnight, first shown, last shown)` per day, in order. A day the window only partly
	covers keeps the part that is shown, so its label can be centred on what a reader actually sees.
	"""
	if end <= start:
		return []
	spans = []
	dayStart = start.replace(hour=0, minute=0, second=0, microsecond=0)
	while dayStart < end:
		dayEnd = _nextMidnight(dayStart)
		first, last = max(dayStart, start), min(dayEnd, end)
		if last > first:
			spans.append((dayStart, dayEnd, first, last))
		dayStart = dayEnd
	return spans


def dayCaption(day: datetime, today: datetime, fmt: str = '%a %-d', todayText: Optional[str] = 'Today') -> str:
	"""A day's label: the today wording on the current local day, else `fmt` over the day's date."""
	if todayText and day.date() == today.date():
		return todayText
	return formatTime(fmt, day)


def dayLabelX(center: datetime, viewStart: datetime, viewEnd: datetime, pixelSeconds: float, current: datetime,
              width: float = 0.0, horizontal: AlignmentFlag = AlignmentFlag.HorizontalCenter) -> float:
	"""Where a day label goes, in the graph's pixels: centred on `center`, then held inside the visible window so a
	partly shown first or last day keeps its whole word on the graph instead of being clipped at the edge."""
	x = (center - current).total_seconds() * pixelSeconds
	left = (viewStart - current).total_seconds() * pixelSeconds
	right = (viewEnd - current).total_seconds() * pixelSeconds
	if width <= 0 or width >= right - left:
		return x
	before = 0.0 if horizontal.isLeft else 1.0 if horizontal.isRight else 0.5
	return clamp(x, left + before * width, right - (1 - before) * width)


class DayLabel(TimestampLabel):
	"""A day name as a die-cut hole in the dashboard, not a word drawn on it.

	The glyph is filled with a shallow backing tone; inside its top edge a dark sliver is the shadow the surface
	casts into the hole, and inside its bottom edge a light sliver is the cut edge catching the light. Both slivers
	are the letter path minus the same path nudged a pixel or two, so they follow every curve of the glyph.

	The current day is the exception: it is painted as a solid word in the labels' colour (`$text` by default), so
	"Today" reads at once against the hollow days beside it.
	"""

	cutout = 0.02  # the sliver's width, a share of the glyph height
	visibleStart: Optional[datetime] = None
	visibleEnd: Optional[datetime] = None

	@property
	def isToday(self) -> bool:
		return isinstance(self.value, datetime) and self.value.date() == now().date()

	@property
	def spanTime(self) -> datetime:
		"""Midpoint of the part of this day the graph shows (the whole day when it is all in view)."""
		dayStart = self.value.replace(hour=0, minute=0, second=0, microsecond=0)
		dayEnd = _nextMidnight(dayStart)
		first = max(dayStart, self.visibleStart) if self.visibleStart is not None else dayStart
		last = min(dayEnd, self.visibleEnd) if self.visibleEnd is not None else dayEnd
		if last <= first:
			first, last = dayStart, dayEnd
		return first + (last - first) / 2

	def paint(self, painter: 'QPainter', option, widget=None):
		path = self.path()
		if path.isEmpty():
			return
		painter.save()
		painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
		if self.isToday:
			painter.fillPath(path, QBrush(self.labelGroup.color.QColor))
			painter.restore()
			return
		painter.fillPath(path, QBrush(QColor(255, 255, 255, 96)))
		# The slivers are path booleans (a few ms per label): made once per glyph path, not on every repaint.
		cached = getattr(self, '_cutCache', None)
		if cached is not None and cached[0] == path:
			dark, light = cached[1], cached[2]
		else:
			depth = max(1.0, path.boundingRect().height() * self.cutout)
			dark = path.subtracted(path.translated(0.0, depth))
			light = path.subtracted(path.translated(0.0, -depth))
			self._cutCache = (QPainterPath(path), dark, light)
		painter.fillPath(dark, QBrush(QColor(0, 0, 0, 170)))
		painter.fillPath(light, QBrush(QColor(255, 255, 255, 90)))
		painter.restore()

	@property
	def allowedWidth(self) -> float:
		"""No wider than the part of the day the graph shows: a partial day gets a smaller label, never one that
		runs over its neighbour."""
		if self.visibleStart is not None and self.visibleEnd is not None:
			return max(0.0, (self.visibleEnd - self.visibleStart).total_seconds() * self.graph.pixelsPerSecond)
		return super().allowedWidth

	@property
	def isLegible(self) -> bool:
		"""A sliver of a day at the graph's edge is left without a label rather than shrunk to a speck."""
		if self.visibleStart is None or self.visibleEnd is None:
			return True
		return self.currentTextRect().height() * self.getTextScale() >= self.limitRect.height() * 0.5

	@property
	def text(self) -> str:
		if not self._value:
			return ''
		fmt = self.format or getattr(self.labelGroup, 'format_spec', None)
		if not isinstance(fmt, str):
			fmt = '%a %-d'
		return dayCaption(self.value, now(), fmt, getattr(self.labelGroup, 'today', 'Today'))

	@property
	def x(self) -> float:
		pps = self.graph.pixelsPerSecond
		if self.visibleStart is None or self.visibleEnd is None:
			return (self.spanTime - now()).total_seconds() * pps
		width = self.boundingRect().width() * self.getTextScale()
		return dayLabelX(self.spanTime, self.visibleStart, self.visibleEnd, pps, now(), width, self.alignment.horizontal)

	@Text.value.setter
	def value(self, value: datetime):
		# The day keeps its midnight, so the label is placed from the day it belongs to, not from a noon stand-in.
		Text.value.fset(self, value)
		self.refresh()
		self.setPos(self.x, self.y)


class DayLabels(HourLabels):
	__defaults__ = {
		'position': DisplayPosition.Top,
		'offset':   Size.Height(0.02, relative=True),
		'height':   Size.Height(0.09, relative=True),
		'format':   '%a %-d',
		'today':    'Today',
	}

	spread = timedelta(days=1)

	def _visibleWindow(self) -> tuple[datetime, datetime]:
		"""The time span the graph is showing: where its left edge sits to one range further on.

		The edge is read from the proxy's own place (labels and the plots share its coordinates), not from a cached
		start that may still lag a layout pass.
		"""
		graph = self.graph
		pps = graph.pixelsPerSecond
		proxy = getattr(graph, 'proxy', None)
		if proxy is not None and pps:
			start = now() - timedelta(seconds=proxy.pos().x() / pps)
		else:
			start = getattr(graph, 'leftTime', None)
			if start is None:
				start = graph.timeframe.displayPosition
		return start, start + graph.timeframe.range

	def refresh(self):
		if not self.enabled:
			for i in self:
				i.hide()
			return
		if self.surface.scene() is None:
			return
		start, end = self._visibleWindow()
		spans = daySpans(start, end)
		self.resize(len(spans))
		for label, (dayStart, _dayEnd, first, last) in zip(self, spans):
			label.visibleStart = first
			label.visibleEnd = last
			label.value = dayStart
			label.setVisible(label.isLegible)

	@StateProperty(key='today', default='Today', allowNone=True, after=refresh)
	def today(self) -> Optional[str]:
		"""What the current day's label reads instead of its weekday and date; `None` (or `false`) for the same on every day."""
		return getattr(self, '_today', 'Today')

	@today.setter
	def today(self, value: Optional[str]):
		self._today = value

	@today.decode
	def today(value: str | bool | None):
		return None if value is False else value

	def __init__(self, *args, **kwargs):
		super(DayLabels, self).__init__(*args, **kwargs)
		self.source.setInterval(timedelta(days=1))

	def labelFactory(self, **kwargs):
		kwargs.pop('spread', None)
		if 'value' not in kwargs:
			kwargs['value'] = now()
		kwargs['scaleToFit'] = True
		fmt = self.format_spec if isinstance(self.format_spec, str) else None
		kwargs['format'] = fmt or '%a %-d'
		label = DayLabel(labelGroup=self, data=self, spread=self.spread, **kwargs)
		# label.setFlag(QGraphicsItem.ItemSendsGeometryChanges, False)
		label.setFlag(QGraphicsItem.ItemSendsScenePositionChanges, False)
		return label

	def _set_fill_brush(self, brushes):
		# The cutout paints itself, so a group refill has nothing to do here.
		return


# Section Graph Annotations
class DayAnnotations(Surface, Stateful, tag=...):

	def __init__(self, graph: 'GraphPanel', **kwargs):
		self.graph = graph.parentItem()
		super(DayAnnotations, self).__init__(parent=graph)
		self.statefulParent = self.graph

		self.hourLabels = HourLabels(graph=self.graph, surface=self)
		self._dayLabels = DayLabels(graph=self.graph, surface=self)
		self.hourLines = TimeMarkers(self)
		self.prep_init(stateful_parent=self.graph, stateful_key='annotations')
		self.state = self.add_defaults_to_state(kwargs)

		LevityDashboard.clock.sync.connect(self.updateItem)
		self.setFlag(QGraphicsItem.ItemClipsChildrenToShape)
		self.setFlag(QGraphicsItem.ItemClipsToShape)

		self.scene().view.resizeFinished.connect(self.onFrameChange)
		self.graph.timeframe.changed.connect(self.onTimeScaleChange)
		self.graph.signals.resized.connect(self.onFrameChange)
		self.setZValue(-100)
		self.setCacheMode(QGraphicsItem.ItemCoordinateCache)

	@property
	def surface(self) -> 'GraphProxy':
		return self.parentItem()

	def _afterSetState(self):
		self.hourLabels.refresh()
		self.hourLines.refresh()
		self.dayLabels.refresh()

	@Slot(Axis)
	def onTimeScaleChange(self, axis: Axis):
		self.hourLabels.onDataChange(axis)
		self.hourLines.onAxisChange(axis)
		self.dayLabels.onDataChange(axis)

	def onFrameChange(self, axis: Axis = Axis.Both):
		self.setTransform(self.graph.proxy.t)
		self.hourLabels.onAxisTransform(axis)
		self.hourLines.onAxisChange(axis)
		self.dayLabels.onDataChange(axis)
		self.graph.applySafeArea()

	@StateProperty(key='enabled', default=True, allowNone=False, singleVal=True)
	def enabled(self) -> bool:
		return self.isVisible() and self.isEnabled()

	@enabled.setter
	def enabled(self, value: bool):
		self._configured = True
		self.setVisible(value)
		self.setEnabled(value)

	@enabled.after
	def enabled(self):
		self.hourLabels.refresh()
		self.hourLines.refresh()
		self.dayLabels.refresh()

	@StateProperty(key='lines', default=Stateful, link=TimeMarkers)
	def lines(self) -> TimeMarkers:
		return self.hourLines

	@StateProperty(key='hourLabels', default=Stateful, link=HourLabels)
	def labels(self) -> HourLabels:
		return self.hourLabels

	@StateProperty(key='dayLabels', default=Stateful, link=DayLabels)
	def dayLabels(self) -> DayLabels:
		return self._dayLabels

	def timeStart(self):
		figures = [figure.figureMinStart for figure in self.graph.figures if figure.plots]
		if figures:
			figures.append(self.graph.timeframe.historicalStart)
			return min(figures)
		return self.graph.timeframe.historicalStart

	def displayStart(self):
		return self.graph.timeframe.historicalStart

	def timeEnd(self):
		figures = [figure.figureMaxEnd for figure in self.graph.figures if figure.plots]
		if figures:
			return max(figures)
		return self.graph.timeframe.max

	def timeRange(self):
		return self.timeEnd() - self.timeStart()

	def rect(self):
		return self.graph.proxy.boundingRect()

	def boundingRect(self):
		return self.parentItem().rect()

	def updateChildren(self):
		for child in self.childItems():
			child.update()

	def updatePosition(self):
		rect = self._rect
		pos = rect.topLeft()
		self.setPos(pos)

	def updateItem(self):
		self.setTransform(self.graph.proxy.t)
		self.hourLabels.refresh()
		self.hourLines.refresh()
		self.dayLabels.refresh()


# Section AxisSignal
class AxisSignal(QObject):
	__signal = Signal(Axis)
	log = log.getChild('AxisSignal')

	def __init__(self, parent: _Panel):
		super(AxisSignal, self).__init__()
		self.__axis = Axis.Neither
		self.parent = parent
		self.timer = QTimer(singleShot=True, interval=200)
		self.timer.timeout.connect(self.__announce)

	def announce(self, axis: Axis, instant: bool = False):
		self.__axis |= axis
		if instant:
			self.__announce()
		else:
			# announcements arrive from plugin worker threads
			startTimerSafe(self.timer)

	def __announce(self):
		# if QThread.currentThread() is not LevityDashboard.app.thread():
		# 	self.__announce()
		# 	return
		self.__signal.emit(self.__axis)
		self.__axis = Axis.Neither

	def connectSlot(self, slot: Callable):
		return connectSignal(self.__signal, slot)

	def disconnectSlot(self, slot: Callable):
		return disconnectSignal(self.__signal, slot)


_Figure = ForwardRef('Figure')


# Section CurrentTimeIndicator
class CurrentTimeIndicator(QGraphicsLineItem, Stateful, tag=...):

	# staticmethod is required as of Python 3.14: functools.partial gained
	# descriptor support, so a bare partial() as a class attribute now binds
	# self as its first positional arg when accessed via an instance - which
	# datetime.now(tz=...) doesn't accept, raising "takes at most 1 argument
	# (2 given)". staticmethod restores the old "plain callable" behavior.
	_time = staticmethod(partial(datetime.now, tz=LOCAL_TIMEZONE))

	def __init__(self, graph: 'GraphPanel', signal: Signal = None, **kwargs):
		self.graph = graph
		super(CurrentTimeIndicator, self).__init__()
		connectSignal(signal, self.updatePosition)
		self.setParentItem(graph.proxy)
		self.setPen(QPen(Qt.red, 1))
		self.updatePath()
		self.updatePosition()
		self.prep_init(stateful_parent=graph, stateful_key='indicator')
		self.state = self.add_defaults_to_state(kwargs)
		self._configured = False
		# An indicator nobody configured: a small graph gets a quiet one.
		self.setOpacity(getattr(graph, 'indicatorOpacity', 1.0))

	def updatePath(self, rect = None):
		self.setLine(0, 0, 0, (rect or self.parentItem().rect()).height())
		self.updatePosition()

	def updatePosition(self):
		self.setPos(self.currentPosition, 0)

	def updateAppearance(self):
		color = self.color
		self.setPen(QPen(color.QColor, self.weight_px))

	def paint(self, painter, option, widget=None):
		# A graph of readings only up to now has nothing ahead of the line to tell apart from the past.
		if getattr(self.graph, 'historyOnly', False):
			return
		super().paint(painter, option, widget)

	def set_time_method(self, func: Callable):
		if func is None:
			del self._time
			return
		self._time = func

	@property
	def currentPosition(self) -> float:
		t = self._time()
		return (t - self.graph.timeframe.start).total_seconds() * self.graph.pixelsPerSecond

	@StateProperty(key='enabled', default=True, allowNone=False, singleVal=True)
	def enabled(self) -> bool:
		return self.isVisible() and self.isEnabled()

	@enabled.setter
	def enabled(self, value: bool):
		self._configured = True
		self.setVisible(value)
		self.setEnabled(value)

	@StateProperty(key='color', default=Color.role('series-1'), allowNone=False, singleVal=True, after=updateAppearance)
	def color(self) -> Color:
		return self._color

	@color.setter
	def color(self, value: Color):
		self._color = value
		self._configured = True

	@color.decode
	def color(self, value: str | dict | tuple | list) -> Color:
		if isinstance(value, str):
			try:
				return Color.presets[value]
			except KeyError:
				pass
		if isinstance(value, (str, dict, tuple, list)):
			try:
				value = Color.decode(value)
			except ValueError:
				log.warning(f'Invalid color \'{value}\' for time indicator')
				value = Color.role('series-1')
		return value

	@StateProperty(key='opacity', default=1.0)
	def _opacity(self) -> float:
		return self.opacity()

	@_opacity.setter
	def _opacity(self, value: float):
		self._configured = True
		self.setOpacity(value)

	@StateProperty(key='weight', default=Size.Width(1, absolute=True), after=updateAppearance)
	def weight(self) -> Dimension | Length:
		return getattr(self, '_weight', None) or Size.Width(1, absolute=True)

	@weight.setter
	def weight(self, value: Dimension | Length):
		self._configured = True
		self._weight = value

	@weight.decode
	def weight(self, value: str) -> Dimension | Length:
		return parseSize(value, Size.Width(1, absolute=True), dimension=DimensionType.width)

	@weight.encode
	def weight(self, value: Dimension | Length) -> str:
		return str(value)

	@property
	def weight_px(self) -> float | int:
		return size_px(self.weight, self.graph.geometry)


class GraphPanel(Panel, tag='graph'):
	isEmpty = False
	figures: List[_Figure]
	timeframe: TimeFrameWindow
	_acceptsChildren: bool = False
	graphZoom: GraphZoom
	log = UILogger.getChild('Graph')
	savable = True

	_scrollable: bool = True

	boundingRect = QGraphicsRectItem.rect

	if TYPE_CHECKING:
		def scene(self) -> LevityScene: ...

	# Section GraphPanel
	def __init__(self, parent: Panel, **kwargs):
		self.__timescalar = 1
		super(GraphPanel, self).__init__(parent=parent, **kwargs)
		self.graphZoom = GraphZoom(self, self.timeframe)
		self.graphZoom.setZValue(1000)
		# Hidden until hoverEnterEvent, which shows it and moves it into place.
		# Shown here, the buttons sit at the panel origin offset by -60 and draw
		# over whatever lies above and left of the graph (the clock's "pm").
		self.graphZoom.setVisible(False)
		self.graphZoom.setEnabled(not self.frozen)
		self.updateSyncTimer()
		self.scene().view.resizeFinished.connect(self.updateSyncTimer)
		# syncDisplay only ever ran off syncTimer, whose interval is one whole
		# pixel of time (~3.4 minutes on a 66h window). Nothing synced the
		# *initial* position, so a freshly loaded graph sat wherever layout put
		# it - measured at ~174px, about ten hours, out of date - until the
		# first tick or a manual refresh. Realtime already uses this signal for
		# the same reason.
		self.scene().view.loadingFinished.connect(self.syncDisplay)
		self.setAcceptHoverEvents(True)
		# self.extra = CurrentTimeIndicator(self, signal=self.signals.resized)
		#
		# def time_func() -> datetime:
		# 	try:
		# 		t: Figure
		# 		t = [i for i in self.graph.figures if any(j.key == 'environment.temperature.temperature' for j in i.plots)][0]
		# 		t: datetime = t.figureMinStart
		# 	except Exception:
		# 		t = now()
		# 	return t
		#
		# self.extra.set_time_method(time_func)
		# self.extra.state = {'color': Color('#8f6aae')}

	def _init_defaults_(self):
		super()._init_defaults_()
		self._paperSpec = None
		self._paperItem = None
		self._penItem = None
		self.isEmpty = False
		self.setFlag(self.GraphicsItemFlag.ItemClipsChildrenToShape, True)
		self.setFlag(self.GraphicsItemFlag.ItemClipsToShape, True)
		self.setAcceptDrops(True)
		self.setAcceptHoverEvents(True)
		# refresh(), not syncDisplay(). syncDisplay only repositions the proxy;
		# the plot paths are built in scene coordinates against timeframe.start,
		# so as the clock advances they need rebuilding, not just moving. That is
		# the whole difference between this timer (which appeared to do nothing
		# over a full day) and hovering the graph and pressing 'r' - which routes
		# through view.refresh -> GraphPanel.refresh -> figure.refresh() first,
		# and visibly reshapes the curves.
		self.syncTimer = QTimer(timeout=self.refresh, interval=300000)
		self.axisTransformed = AxisSignal(self)
		self.signals.resized.connect(self.updateSyncTimer)
		self.signals.resized.connect(lambda *_: self.leftTime is not None and self._notifyAxis())
		self.axisTransformed.connectSlot(self.onAxisChange)
		# The annotations are laid out once per event-loop turn, however many
		# series and axis announcements asked for it in that turn.
		self._pendingFrameAxis = Axis.Neither
		self._frameTimer = QTimer(singleShot=True, interval=0)
		self._frameTimer.timeout.connect(self._flushFrameChange)

	def _afterSetState(self):
		clearCacheAttr(self, 'plots, annotatedPlots')
		self.annotations.onFrameChange(Axis.Both)

	@cached_property
	def proxy(self) -> 'GraphProxy':
		return GraphProxy(graph=self)

	def freeze(self, value: bool = None):
		super().freeze(value)
		if graphZoom := getattr(self, 'graphZoom', None):
			# hoverEnterEvent shows the buttons and places them. Showing them
			# here would leave them at the panel origin.
			graphZoom.setVisible(False)

	@StateProperty(default=Stateful, allowNone=False, dependencies={'items', 'timeframe'}, accepts=dict, link=DayAnnotations)
	def annotations(self) -> DayAnnotations:
		return self._annotations

	@annotations.setter
	def annotations(self, value: DayAnnotations):
		self._annotations = value

	@annotations.factory
	def annotations(self) -> DayAnnotations:
		self._annotations = DayAnnotations(self.proxy)
		return self._annotations

	@annotations.update
	def annotations(self, value):
		self.annotations.state = value

	@StateProperty(key='shadow', default=True, allowNone=False)
	def shadow(self) -> bool:
		"""Whether lines, bars, symbols and value labels throw the sun's shadow. `false` draws the graph flat, for a plain card."""
		return getattr(self, '_shadow', True)

	@shadow.setter
	def shadow(self, value: bool):
		self._shadow = bool(value)

	@StateProperty(key='paper', default=None, allowNone=True, repr=True)
	def paper(self) -> Optional[dict]:
		"""Paper chart recorder background: ``{colour, grid, speed, pen, holes, drum, grain}``.

		A ruled paper background that scrolls with the graph's own time axis, with a
		pen at the line's right end. The paper is one cached picture moved by a blit;
		a stale source lifts the pen off the paper. ``grid: none`` leaves the paper
		plain. ``speed`` is ``auto`` (roughly the graph window) or a span such as ``1h``
		between vertical rules.
		"""
		return getattr(self, '_paperSpec', None)

	@paper.setter
	def paper(self, value: Optional[dict]):
		self._paperSpec = value
		self._applyPaper()

	@paper.decode
	def paper(self, value):
		return decodePaper(value)

	@paper.encode
	def paper(self, value):
		return encodePaper(value)

	def _applyPaper(self):
		paper, pen = getattr(self, '_paperItem', None), getattr(self, '_penItem', None)
		if self._paperSpec is None:
			if paper is not None:
				paper.close()
			if pen is not None:
				pen.close()
			return
		if paper is None:
			paper = self._paperItem = RecorderPaper(self)
		if pen is None:
			pen = self._penItem = RecorderPen(self)
		paper.config = self._paperSpec
		pen.config = self._paperSpec
		paper.refresh()
		pen.refresh()

	def _touchRecorder(self):
		"""Move/repaint the paper and pen when the axis or the panel changes."""
		if self._paperSpec is None:
			return
		for item in (getattr(self, '_paperItem', None), getattr(self, '_penItem', None)):
			if item is not None:
				try:
					item.update()
				except RuntimeError:
					pass

	@StateProperty(key='behind', default=False, allowNone=False)
	def behind(self) -> bool:
		"""Draw this graph under every sibling in its container, so readings laid over it stay sharp and clear of its blur (`true`). Off by default: items draw in the order the container gives them."""
		return getattr(self, '_behind', False)

	@behind.setter
	def behind(self, value: bool):
		self._behind = bool(value)
		if self._behind:
			self.sendBehind()
			scene = self.scene()
			if scene is not None and not getattr(self, '_behindHooked', False):
				self._behindHooked = True
				scene.view.loadingFinished.connect(self.sendBehind)  # the loader numbers the siblings after this item is built

	def sendBehind(self):
		if not getattr(self, '_behind', False) or self.parentItem() is None:
			return
		others = [item.zValue() for item in self.parentItem().childItems() if item is not self and not item.flags() & QGraphicsItem.ItemStacksBehindParent]
		if others and self.zValue() >= min(others):
			self.setZValue(min(others) - 1)

	@StateProperty(key='safe-area', default=None, allowNone=True)
	def safeArea(self) -> dict | None:
		"""Where the graph's labels stop (hour, value and peak labels hide past it; the strip, day names and blur run on): `{right: 28%}` leaves that share of the graph's width at the right edge label-free, `{until: [bedroom, terrarium], gap: 1%}` stops them just short of the named siblings' left edge. Off by default."""
		return getattr(self, '_safeArea', None)

	@safeArea.setter
	def safeArea(self, value):
		self._safeArea = value
		self.applySafeArea()

	@safeArea.decode
	def safeArea(self, value):
		if value in (None, False, '', 'off'):
			return None
		if not isinstance(value, dict) or not set(value) <= {'right', 'until', 'gap'}:
			raise ValueError(f'safe-area is a mapping of right, or until and gap, not {value!r}')
		out = {}
		for key in ('right', 'gap'):
			if key in value:
				text = str(value[key]).strip()
				number = float(text[:-1]) / 100 if text.endswith('%') else float(text)
				if not 0 <= number <= 1:
					raise ValueError(f'safe-area {key} is a share between 0 and 1, not {value[key]!r}')
				out[key] = number
		if 'until' in value:
			names = value['until']
			out['until'] = [names] if isinstance(names, str) else [str(n) for n in names]
		return out or None

	@safeArea.encode
	def safeArea(self, value):
		return None if not value else {k: (list(v) if isinstance(v, (list, tuple)) else v) for k, v in value.items()}

	def _safeLimit(self) -> float | None:
		"""The scene x past which labels hide, or None."""
		area = self.safeArea
		if not area:
			return None
		rect = self.sceneBoundingRect()
		limit = rect.right() - area.get('right', 0.0) * rect.width() if 'right' in area else None
		if names := area.get('until'):
			for item in (self.parentItem().childItems() if self.parentItem() else ()):
				if item is not self and getattr(item, 'stateName', None) in names and item.isVisible():
					x = item.sceneBoundingRect().left() - area.get('gap', 0.0) * rect.width()
					limit = x if limit is None else min(limit, x)
		return limit

	def applySafeArea(self):
		"""Hide the labels (hour, value and peak labels, not day names) that reach past the safe area, show the ones that now fit."""
		hidden = self.__dict__.setdefault('_safeHidden', set())
		limit = self._safeLimit()
		stack = list(self.childItems())
		seen = []
		while stack:
			item = stack.pop()
			stack.extend(item.childItems())
			if isinstance(item, (PlotLabel, TimestampLabel)) and not isinstance(item, DayLabel):
				seen.append(item)
		for item in seen:
			over = limit is not None and item.sceneBoundingRect().right() > limit
			if over and item.isVisible():
				item.setVisible(False)
				hidden.add(item)
			elif not over and item in hidden:
				item.setVisible(True)
				hidden.discard(item)
		hidden.intersection_update(seen)

	@StateProperty(key='progressive-blur', default=None, allowNone=True)
	def progressiveBlur(self) -> 'ProgressiveBlur | None':
		"""The graph blurs more and more toward one side, as when a full-width strip passes behind a card: ``true`` or ``{from, to, radius, dim, edge}``. Off by default. See `lib/ui/progressiveblur.py`."""
		return getattr(self, '_progressiveBlur', None)

	@progressiveBlur.setter
	def progressiveBlur(self, value):
		self._progressiveBlur = value
		effect = self.graphicsEffect()
		if value is None:
			if isinstance(effect, ProgressiveBlurEffect):
				self.setGraphicsEffect(None)
		elif isinstance(effect, ProgressiveBlurEffect):
			effect.setSetting(value)
		else:
			self.setGraphicsEffect(ProgressiveBlurEffect(value, owner=self))

	@progressiveBlur.decode
	def progressiveBlur(self, value):
		return ProgressiveBlur.decode(value)

	@progressiveBlur.encode
	def progressiveBlur(self, value):
		return None if value is None else value.encode()

	@StateProperty(default=True)
	def scrollable(self) -> bool:
		return self._scrollable

	@scrollable.setter
	def scrollable(self, value: bool):
		self._scrollable = value
		self.proxy.setFlag(self.GraphicsItemFlag.ItemIsMovable, value)

	@StateProperty(default=Stateful, allowNone=False)
	def indicator(self) -> 'CurrentTimeIndicator':
		return self._indicator

	@indicator.setter
	def indicator(self, value: CurrentTimeIndicator | None):
		self._indicator = value

	@indicator.factory
	def indicator(self) -> 'CurrentTimeIndicator':
		return CurrentTimeIndicator(self, signal=self.signals.resized)

	@indicator.condition(method='get')
	def indicator(self, value) -> bool:
		# An indicator nobody configured is the graph's own; saving it writes a derived colour.
		return getattr(value, '_configured', False)

	@property
	def indicatorEnabled(self) -> bool:
		return getattr(self, '_indicator', None) is not None

	def highlightFigure(self, figure: 'Figure'):
		for i in self.figures:
			i.setOpacity(0.3 if i is not figure else 1)

	def clearHighlight(self):
		for i in self.figures:
			i.setOpacity(1)

	@cached_property
	def contextMenu(self):
		return GraphMenu(self)

	@Slot(Axis)
	def onAxisChange(self, axis: Axis):
		# @Slot(Axis)
		# def onAxisChange(self, axis: Axis):
		if axis & Axis.X:
			self.__clearCache()
			if getattr(self, '_annotations', None):
				self._pendingFrameAxis |= axis
				startTimerSafe(self._frameTimer)
		self.updateSyncTimer()
		self._touchRecorder()

	def _flushFrameChange(self):
		axis, self._pendingFrameAxis = self._pendingFrameAxis, Axis.Neither
		if axis and (annotations := getattr(self, '_annotations', None)):
			annotations.onFrameChange(axis)

	def parentResized(self, *args):
		super(GraphPanel, self).parentResized(*args)
		self.axisTransformed.announce(Axis.Both)
		self._touchRecorder()

	def __clearCache(self):
		clearCacheAttr(self, 'timescalar', 'contentsTimespan', 'contentsMaxTime', 'contentsMinTime', 'contentsRect')

	def setRect(self, rect: QRectF):
		before = self.width()
		super(GraphPanel, self).setRect(rect)
		self.__clearCache()
		if self.leftTime is not None and self.width() != before:
			# The place of the plot is so many pixels from now, so a new width moves it. The timer would get to it
			# only when the plot has to move by a pixel, minutes later.
			self.syncDisplay()
		self._touchRecorder()

	def updateSyncTimer(self):
		interval = self.syncTimer.interval()
		newInterval = self.msPerPixel
		if int(newInterval / 1000) < int(interval / 1000):
			updateFrequency = Second(newInterval / 1000).auto
			log.debug(f"Graph update frequency changed to {updateFrequency:format={'{value}'}} {type(updateFrequency).pluralName.lower()}")
			# start(msec) sets the interval and (re)starts in one thread-safe call
			startTimerSafe(self.syncTimer, newInterval)
		elif not self.syncTimer.isActive():
			# Never restart a running timer: every data push lands here through
			# onAxisChange, and QTimer.start on an active timer resets its
			# countdown. A source that pushes more often than the interval (a
			# minute, against ~3 minutes) kept it from ever firing, so refresh
			# and syncDisplay never ran again and the plot drifted off the graph.
			startTimerSafe(self.syncTimer)

	@property
	def historyOnly(self) -> bool:
		"""True for a mini graph whose series all end at about now: no forecast, so no now line and no empty space ahead."""
		return False

	@defer
	def syncDisplay(self):
		t = self.timeframe.displayPosition
		# A window that steps by the hour, or one told to begin in the past, stands where it says. Only a graph with
		# neither slides back to show the first of its data: with an `offset` of -24h and a day of extra lookback for
		# the smoothing, that showed the day before yesterday's end instead of the last 24 hours.
		if not self.timeframe.wholeHours and self.timeframe.offset >= timedelta(0):
			t = min(t, min((figure.figureMinStart for figure in self.figures), default=t))
		if self.historyOnly:
			# end the window at now, on the right edge
			t = min(t, self.timeframe.start - self.timeframe.range)
		self.proxy.snapToTime(t)
		self.leftTime = t
		self._notifyAxis()
		self.applySafeArea()
		# The "now" indicator only repositions on an actual panel resize
		# (its updatePosition is wired to self.signals.resized, never to a
		# timer) - piggyback on this timer, already ticking at msPerPixel
		# (one pixel of movement per fire, scaled to zoom), instead of
		# running a second independent timer for the same cadence.
		if (indicator := getattr(self, '_indicator', None)) is not None:
			indicator.updatePosition()
		self._touchRecorder()

	leftTime: Optional[datetime] = None

	def timeToX(self, time: datetime) -> float:
		"""Where `time` sits on the graph, in this panel's own coordinates (0 is its left edge). Needs one `syncDisplay` first."""
		if self.leftTime is None:
			raise ValueError('the graph has not placed its time axis yet')
		return (time - self.leftTime).total_seconds() * self.pixelsPerSecond

	def watchAxis(self, callback):
		"""Call `callback()` whenever the time axis moves a pixel or more or the graph is resized (items placed by time)."""
		self.__dict__.setdefault('_axisWatchers', []).append(callback)

	def _notifyAxis(self, force: bool = False):
		stamp = (self.leftTime, self.width())
		last = self.__dict__.get('_axisStamp')
		if not force and last is not None and last[1] == stamp[1] and abs((stamp[0] - last[0]).total_seconds() * self.pixelsPerSecond) < 1:
			return
		self._axisStamp = stamp
		for callback in list(self.__dict__.get('_axisWatchers', ())):
			try:
				callback()
			except RuntimeError:
				self._axisWatchers.remove(callback)  # its item is gone

	def refresh(self):
		for figure in self.figures:
			figure.refresh()
		self.syncDisplay()
		self._touchRecorder()

	@property
	def msPerPixel(self) -> int:
		'''
		Returns the number of milliseconds per pixel.  Useful for deciding how often to update
		the display.
		:return: How many milliseconds span each pixel
		:rtype: int
		'''
		return round(self.timeframe.seconds / (self.width() or 1) * 1000)

	@property
	def pixelsPerSecond(self) -> float:
		"""
		Returns the number of pixels per second.  Useful for determining the width of a bar.
		:return: How many pixels span each second
		:rtype: float
		"""
		return self.width() / (self._timeframe.seconds or self.width() or 1)

	@property
	def pixelsPerMinute(self) -> float:
		"""
		Returns the number of pixels per minute.  Useful for determining the width of a bar.
		:return: How many pixels span each minute
		:rtype: float
		"""
		return self.width() / (self._timeframe.minutes or self.width() or 1)

	@property
	def pixelsPerHour(self):
		return self.width() / (self._timeframe.hours or self.width() or 1)

	@property
	def pixelsPerDay(self):
		return self.width() / (self._timeframe.days or self.width() or 1)

	@property
	def secondsPerPixel(self):
		return self._timeframe.seconds / (self.width() or 1)

	@property
	def minutesPerPixel(self):
		return self._timeframe.minutes / (self.width() or 1)

	@property
	def hoursPerPixel(self):
		return self._timeframe.hours / (self.width() or 1)

	@property
	def daysPerPixel(self):
		return self._timeframe.days / (self.width() or 1)

	def wheelEvent(self, event: QGraphicsSceneWheelEvent):
		delta = 1 if event.delta() > 0 else -1

		if not self._scrollable and not event.modifiers() & Qt.ControlModifier:
			event.ignore()
			return

		if event.modifiers() & Qt.ControlModifier:
			multiplier = self.pixelsPerHour * 3
		elif event.modifiers() & Qt.ShiftModifier:
			multiplier = self.pixelsPerHour
		else:
			multiplier = self.pixelsPerMinute * 15

		self.proxy.moveBy(delta * multiplier, 0)

	def hoverEnterEvent(self, event: QGraphicsSceneHoverEvent):
		if self.graphZoom.isEnabled():
			self.graphZoom.setVisible(True)
			self.graphZoom.updatePosition()
		event.ignore()
		super(GraphPanel, self).hoverEnterEvent(event)

	def hoverLeaveEvent(self, event: QGraphicsSceneHoverEvent):
		self.graphZoom.setVisible(False)
		event.ignore()
		super(GraphPanel, self).hoverLeaveEvent(event)

	@property
	def name(self) -> str:
		return f'{self.__class__.__name__}-0x{self.uuidShort}'

	@property
	def timeframeIncrement(self):
		days = self.timeframe.rangeSeconds / 60 / 60 / 24
		if days < 1:
			return timedelta(hours=3)
		elif days < 2:
			return timedelta(hours=6)
		elif days < 5:
			return timedelta(hours=12)
		elif days < 10:
			return timedelta(days=1)
		hour = self.timeframe.rangeSeconds / 60 / 60
		if hour < 24:
			return timedelta(days=1)
		elif hour < 18:
			return timedelta(hours=1)
		elif hour < 12:
			return timedelta(minutes=30)
		elif hour < 6:
			return timedelta(minutes=15)
		else:
			return timedelta(minutes=5)

	def dragEnterEvent(self, event: QGraphicsSceneDragDropEvent):
		if event.mimeData().hasFormat('application/panel-valueLink'):
			event.acceptProposedAction()
			return
		event.ignore()
		super().dragEnterEvent(event)

	@property
	def fontSize(self):
		return min(max(self.rect().height() * 0.1, 30, min(self.rect().width() * 0.06, self.rect().height() * .2)), 100)

	def plotLineWeight(self) -> float:
		weight = self.rect().height() * _GOLDEN * 0.005
		weight = weight if weight > 8 else 8.0
		return weight

	def itemChange(self, change, value):
		if change == QGraphicsItem.ItemTransformHasChanged:
			self.signals.transformChanged.emit(value)
		elif change == QGraphicsItem.ItemChildAddedChange:
			if isinstance(value, (Incrementer, IncrementerGroup)):
				value.setZValue(10000)
			elif isinstance(value, Figure):
				clearCacheAttr(self, 'plots', 'annotatedPlots', 'figures')
		elif change == QGraphicsItem.ItemChildRemovedChange:
			if isinstance(value, Figure):
				clearCacheAttr(self, 'plots', 'annotatedPlots', 'figures')
		return super(GraphPanel, self).itemChange(change, value)

	@classmethod
	def validate(cls, item: dict, context=None) -> bool:
		panelValidation = super(GraphPanel, cls).validate(item, context)
		timeframe = item.get('timeframe', {})
		if timeframe:
			timeframe = TimeFrameWindow.validate(timeframe)
		else:
			timeframe = True
		return panelValidation and timeframe

	@cached_property
	def figures(self):
		return sorted([figure for figure in self.proxy.childItems() if isinstance(figure, Figure)], key=lambda x: x.zValue())

	@StateProperty(key='figures', default=[], sortOrder=-1, dependencies={'timeframe', 'scrollable'})
	def items(self) -> list['Figure']:
		return self.figures[::-1]

	@items.setter
	def items(self, items):
		existing = self.figures.copy()
		for figureState in reversed(items):
			ns = SimpleNamespace(**figureState)
			match existing:
				case []:
					Figure(graph=self, surface=self.proxy, **figureState)
				case [Figure(name=ns.figure) as fig, *_]:
					existing.remove(fig)
					fig.state = Figure.expandLayers(figureState)
				case [*_]:
					fig = sorted(
						existing,
						key=lambda figure: len({f for f in figure.plotData} & {i for i, j in figureState.items() if isinstance(j, dict)}),
						reverse=True
					)[0]
					existing.remove(fig)
					fig.state = Figure.expandLayers(figureState)
				case _:
					pass

	@items.after
	def items(self):
		self.figures.sort(key=lambda figure: figure.zValue())

	@StateProperty(key='timeframe', default=TimeFrameWindow(), sortOrder=0, allowNone=False)
	def timeframe(self) -> TimeFrameWindow:
		return self._timeframe

	@timeframe.setter
	def timeframe(self, value):
		if isinstance(value, dict):
			value = TimeFrameWindow(**value)
		value.connectItem(self.updateSyncTimer)
		if hasattr(self, '_timeframe'):
			self._timeframe.disconnectItem(self.updateSyncTimer)
		self._timeframe = value

	@timeframe.encode
	def timeframe(value: TimeFrameWindow) -> dict:
		return value.state

	@timeframe.factory
	def timeframe(self) -> TimeFrameWindow:
		return TimeFrameWindow()

	@timeframe.update
	def timeframe(self, value: dict):
		self.timeframe.state = value

	@timeframe.after
	def timeframe(self):
		self.syncTimer.setInterval(self.msPerPixel)

	@cached_property
	def contentsTimespan(self) -> timedelta:
		timeframe: TimeFrameWindow = self.timeframe
		if self.figures and any(figure.plots for figure in self.figures):
			figureMinStart = (*(figure.figureMinStart for figure in self.figures), timeframe.historicalStart)
			figureMaxEnd = (*(figure.figureMaxEnd for figure in self.figures), timeframe.end)
			return max(figureMaxEnd) - min(figureMinStart)
		return self.timeframe.range

	@cached_property
	def contentsMaxTime(self) -> datetime:
		if self.figures and any(figure.plots for figure in self.figures):
			return max(figure.figureMaxEnd for figure in self.figures)
		return self.timeframe.end

	@cached_property
	def contentsMinTime(self) -> datetime:
		if self.figures and any(figure.plots for figure in self.figures):
			return min(figure.figureMinStart for figure in self.figures)
		return self.timeframe.start

	@cached_property
	def timescalar(self) -> float:
		if self.figures and any(figure.plots for figure in self.figures):
			value = self.contentsTimespan / self.timeframe.range
		else:
			value = 1
		return value

	@property
	def dataWidth(self) -> float:
		return self.width() * self.timescalar

	@cached_property
	def plots(self) -> List[GraphItemData]:  # !TODO: make this more efficient
		# return a flat list of all the plots from all the figures
		return [plotList for figure in self.figures for plotList in figure.plotData]

	@cached_property
	def annotatedPlots(self) -> List[GraphItemData]:
		return [plot for plot in self.plots if plot.labeled]

	@cached_property
	def contentsRect(self) -> QRectF:
		width = self.contentsTimespan.total_seconds() / (self.secondsPerPixel or 1)
		height = self.height()
		x = (self.contentsMinTime.timestamp() - now().timestamp()) / (self.secondsPerPixel or 1)
		y = 0
		return QRectF(x, y, width, height)


class MiniGraph(GraphPanel, tag='mini-graph'):
	_scrollable = False
	indicatorOpacity = 0.3

	__defaults__ = {
		'scrollable':  False,
		'timeframe':   {
			'hours':    3,
			'lookback': {
				'hours': 6
			},
			'offset':   {
				'hours': -0.5
			}
		},
		'annotations': {
			'hourLabels': {
				'position': 'top',
				'height':   '3.5mm',
				'offset':   '5px'
			},
			'dayLabels':  {
				'enabled': False
			},
			'lines':      {
				'enabled': True
			}
		},
		# 'shared': {
		# }
	}

	# Section Graph-Mini
	def __init__(self, parent: Panel, **kwargs):
		super().__init__(parent, **kwargs)
		self.graphZoom.setEnabled(False)
		self.graphZoom.setVisible(False)
		self.setAcceptHoverEvents(True)

	# @StateProperty(inheritFrom=GraphPanel.annotations, default=__defaults__['annotations'])
	@StateProperty(default=__defaults__['annotations'])
	def annotations(self) -> DayAnnotations:
		pass

	@property
	def historyOnly(self) -> bool:
		ends = [
			item.timeframe.max
			for figure in self.figures for item in figure.plotData
			if item.hasData
		]
		if not ends:
			return False
		return max(ends) <= self.timeframe.start + timedelta(minutes=15)


class GraphProxy(QGraphicsItemGroup):
	signals: GraphicsItemSignals = GraphicsItemSignals()

	log = log.getChild('graphProxy')
	graph: GraphPanel

	if TYPE_CHECKING:
		def scene(self) -> LevityScene: ...
		def parentItem(self) -> 'GraphPanel': ...


	# Section #GraphProxy
	def __init__(self, graph):
		super(GraphProxy, self).__init__(graph)
		self.mouseDown = False
		self.graph = graph
		self._previous = graph.rect()

		self.geometry = self.graph.geometry
		self.setFlag(QGraphicsItem.ItemIsMovable, graph.scrollable)
		self.setFlag(QGraphicsItem.ItemSendsGeometryChanges)
		self.setFlag(QGraphicsItem.ItemIsFocusable, False)
		self.setAcceptHoverEvents(True)
		self.setFlag(self.GraphicsItemFlag.ItemClipsChildrenToShape)
		self.setFlag(self.GraphicsItemFlag.ItemClipsToShape)

	@Slot(Axis)
	def onDataRangeChange(self, axis: Axis):
		if axis & Axis.X:
			clearCacheAttr(self.graph, 'timescalar')


	@cached_property
	def pix(self) -> QPixmap:
		items = self.childItems()
		viewTransform = self.scene().view.transform()
		rect = reduce(operator.or_, (viewTransform.mapRect(i.sceneBoundingRect()) for i in items)).toRect().adjusted(-1, -1, 1, 1)
		pix = QPixmap(rect.size())
		pix.fill(Qt.transparent)
		painter = QPainter(pix)
		pix.initPainter(painter)
		painter.setRenderHint(QPainter.Antialiasing)
		opt = QStyleOptionGraphicsItem()
		painter.setWorldTransform(viewTransform)
		painter.setBrush(Qt.NoBrush)
		painter.setPen(Qt.NoPen)
		painter.setBackgroundMode(Qt.TransparentMode)

		def paintChildren(root, item, sceneRect):
			children = item.childItems() if hasattr(item, 'childItems') else ()
			localRect = item.mapRectFromScene(sceneRect).toRect()
			scenePos = item.mapToScene(item.pos())
			localPos = root.mapFromScene(scenePos)
			opt.exposedRect = localRect
			opt.rect = localRect
			item.paint(painter, opt, None)
			for child in children:
				paintChildren(child, root, sceneRect)

		paintChildren(self, self, rect)
		pix.save('test.png', 'PNG')
		return pix

	def mousePressEvent(self, mouseEvent: QGraphicsSceneMouseEvent):
		self.parentItem().setSelected(True)
		self.parentItem().setFocus()
		self.parentItem().refreshHandles()
		self.parentItem().stackOnTop()
		self.mouseDown = True

		if mouseEvent.buttons() == Qt.LeftButton | Qt.RightButton or mouseEvent.modifiers() == Qt.KeyboardModifier.ControlModifier:
			mouseEvent.ignore()
		else:
			self.scene().clearSelection()
			self.setSelected(True)
			mouseEvent.accept()
		super(GraphProxy, self).mousePressEvent(mouseEvent)

	def mouseMoveEvent(self, event: QGraphicsSceneMouseEvent) -> None:
		if event.buttons() == Qt.LeftButton | Qt.RightButton or event.modifiers() == Qt.KeyboardModifier.ControlModifier:
			event.ignore()
		else:
			event.accept()
		super(GraphProxy, self).mouseMoveEvent(event)

	def hoverEnterEvent(self, event: QGraphicsSceneHoverEvent) -> None:
		event.accept()

	def hoverLeaveEvent(self, event: QGraphicsSceneHoverEvent) -> None:
		event.accept()

	def hoverMoveEvent(self, event: QGraphicsSceneHoverEvent) -> None:
		values: List[Tuple[int, str]] = []
		figure_trailing_values: Dict[Figure, str] = {}
		sourceNames: List[str] = []
		event.ignore()
		t = timedelta(seconds=event.pos().x() * self.graph.secondsPerPixel)
		for figure in self.graph.figures:
			plot_strings: List[str] = []
			pos = self.mapToItem(figure, event.pos())
			if not figure.marginRect.contains(pos):
				continue
			count = 0
			figure_name = joinCase(figure.sharedKey.name, itemFilter=str.title)
			for d in figure.plots:
				if d.graphic.shape().contains(data_pos := d.graphic.mapFromItem(figure, pos)):
					count += 1
					d_name = d.key.name
					sourceName = getattr(getattr(d.connectedContainer, 'source', None), 'name', None)
					if sourceName and sourceName not in sourceNames:
						sourceNames.append(sourceName)
					matched_value = d.pos_px_to_value(t).value

					if isinstance(matched_value, Measurement):
						p = matched_value.precision
						matched_value = round(matched_value, p)
					value_string = str(matched_value)
					if d_name.casefold() == figure_name.casefold():
						figure_trailing = value_string
					else:
						d_name = d.connectedContainer.value['title']
						figure_trailing = f''
						plot_strings.append(f'{d_name}: {value_string}')
					figure_trailing_values[figure] = figure_trailing
			if count:
				if count == 1:
					if figure_trailing_values.get(figure, '') == '':
						plot_string = plot_strings[0]
					else:
						plot_string = f"{figure_name}: {figure_trailing_values.get(figure, '')}"
				else:
					plot_string = f"{figure_name}: {figure_trailing_values.get(figure, '')}\n  " + "\n  ".join(plot_strings)
				values.append((count, plot_string))
				event.accept()
		if len(values):
			values.sort(key=lambda x: x[0], reverse=True)
			bottom_text = '\n'.join(i[1] for i in values)
			if sourceNames:
				bottom_text += f'\nSource: {", ".join(sourceNames)}'
			t = Second(t).auto
			timestamp = f'{t:+:simple}' if abs(t.second.int) > 900 else f'now'
			QToolTip.showText(event.screenPos(), f'{timestamp}\n{bottom_text}')
		else:
			QToolTip.hideText()

	def snapToTime(self, time_: datetime):
		timeOffset = self.graph.timeframe.start - time_
		xOffset = timeOffset.total_seconds() * self.graph.pixelsPerSecond
		self.setPos(xOffset, 0)

	@cached_property
	def t(self) -> QTransform:
		return QTransform()

	@cached_property
	def _previous(self) -> QRectF:
		return self.graph.rect()

	def contentsRect(self) -> QRectF:
		return self.graph.contentsRect

	def rect(self):
		return self.graph.contentsRect

	def boundingRect(self):
		return self.graph.contentsRect

	def shape(self):
		shape = self.graph.shape()
		shape = self.mapFromParent(shape)
		return shape

	def visibleRect(self):
		rect = self.graph.rect()
		rect = self.mapRectFromParent(rect)
		return rect

	@property
	def polygon(self) -> QPolygonF:
		rect = self.boundingRect()
		return QPolygonF([rect.topLeft(), rect.topRight(), rect.bottomRight(), rect.bottomLeft()])

	def itemChange(self, change, value):
		if change == QGraphicsItem.ItemPositionChange:
			maxX = -self.graph.timeframe.lookback.total_seconds() * self.graph.pixelsPerSecond
			minX = -self.contentsWidth() + self.graph.rect().right() + maxX
			value = QPointF(sorted((value.x(), minX, maxX))[1], 0)
		return super(GraphProxy, self).itemChange(change, value)

	@property
	def currentTimeFrame(self) -> DateTimeRange:
		visibleRect = self.boundingRect()
		beginningOffsetSeconds = visibleRect.left() / self.pixelsPerSecond
		endOffsetSeconds = visibleRect.right() / self.pixelsPerSecond
		return DateTimeRange(timedelta(seconds=beginningOffsetSeconds), timedelta(seconds=endOffsetSeconds))

	def contentsWidth(self):
		return self.graph.contentsRect.width()

	def contentsX(self):
		return 0


Y_AXIS_DEFAULTS = {'side': 'left', 'ticks': 4, 'format': None, 'size': 12, 'color': None, 'grid': False, 'inset': 4}


class FigureRule(QGraphicsLineItem):
	"""A faint line across a figure at one value: a horizon at zero degrees, a zero line under a trace.

	The figure's `rule:` holds its settings and saves them; this item only draws. Its height comes from the
	figure's own value range, so it moves with the axis like the plots do.
	"""

	def __init__(self, figure: 'Figure', config: Mapping):
		super().__init__(figure.graph)
		self.figure = figure
		self.config = dict(config)
		self.setAcceptedMouseButtons(Qt.NoButton)
		self.setZValue(figure.zValue() + 1)
		figure.axisTransformed.connectSlot(self.refresh)
		figure.dataValueRange.changed.connect(self.refresh)
		self.refresh()

	def configure(self, config: Mapping):
		self.config = dict(config)
		self.refresh()

	def release(self):
		figure = self.figure
		figure.axisTransformed.disconnectSlot(self.refresh)
		with suppress(RuntimeError, TypeError):
			figure.dataValueRange.changed.disconnect(self.refresh)
		if self.scene() is not None:
			self.scene().removeItem(self)

	def onAxisChange(self, *_):
		self.refresh()

	def refresh(self, *_):
		figure = self.figure
		try:
			if not figure.plots:
				raise ValueError('no plots')
			low, span = figure.dataValueRange.min, figure.dataValueRange.range
		except ValueError:
			self.setLine(QLineF())
			return
		share = (float(self.config['at']) - low) / (span or 1)
		y = figure.figureTransform.map(QPointF(0, share)).y()
		rect = QRectF(figure.graph.rect())
		self.setLine(QLineF(rect.left(), y, rect.right(), y))
		colour = QColor(Color.decode(self.config.get('color') or '$faint').QColor)
		colour.setAlphaF(colour.alphaF() * clamp(float(self.config.get('opacity', 0.35)), 0.0, 1.0))
		self.setPen(QPen(colour, float(self.config.get('weight', 0.3))))


class YAxisLabels(QGraphicsItem):
	"""Round values down one edge of a figure, at the height each stands at on the plot.

	It reads the figure's own value range, so the labels move with it, and takes the graph's rect, so
	it draws over the margins the figure leaves free. Not a Stateful item: the figure's `y-axis` holds
	the settings and saves them.
	"""

	def __init__(self, figure: 'Figure', config: Mapping):
		super().__init__(figure.graph)
		self.figure = figure
		self.config = {**Y_AXIS_DEFAULTS, **config}
		self.setZValue(figure.zValue() + 1)
		self.setAcceptedMouseButtons(Qt.NoButton)
		figure.axisTransformed.connectSlot(self.onAxisChange)
		figure.dataValueRange.changed.connect(self.onAxisChange)

	def configure(self, config: Mapping):
		self.config = {**Y_AXIS_DEFAULTS, **config}
		self.update()

	def release(self):
		figure = self.figure
		figure.axisTransformed.disconnectSlot(self.onAxisChange)
		with suppress(RuntimeError, TypeError):
			figure.dataValueRange.changed.disconnect(self.onAxisChange)
		itemLifetime.dispose(self)

	def onAxisChange(self, *_):
		self.prepareGeometryChange()
		self.update()

	def boundingRect(self) -> QRectF:
		return QRectF(self.figure.graph.rect())

	def marks(self) -> list[tuple[float, str]]:
		"""(y in graph pixels, text) for each value the axis shows. Empty until the figure has a range."""
		figure = self.figure
		if not figure.plots:
			return []
		try:
			low, high = figure.dataValueRange.min, figure.dataValueRange.max
			span = figure.dataValueRange.range
		except ValueError:
			return []
		ticks = self.config['ticks']
		values = [float(v) for v in ticks] if isinstance(ticks, (list, tuple)) else niceTicks(low, high, int(ticks))
		step = (values[1] - values[0]) if len(values) > 1 else None
		transform = figure.figureTransform
		rect = self.boundingRect()
		marks = []
		for value in values:
			y = transform.map(QPointF(0, (value - low) / span)).y()
			if rect.top() - 1 <= y <= rect.bottom() + 1:
				marks.append((y, formatTick(value, self.config['format'], step)))
		return marks

	def paint(self, painter: QPainter, option: QStyleOptionGraphicsItem, widget=None):
		config = self.config
		marks = self.marks()
		if not marks:
			return
		rect = self.boundingRect()
		font = QFont(painter.font())
		font.setPixelSize(max(int(config['size']), 1))
		painter.setFont(font)
		metrics = QFontMetricsF(font)
		colour = QColor((config['color'] and Color(config['color']) or Color.text).QColor)
		colour.setAlphaF(colour.alphaF() * 0.7)
		inset = float(config['inset'])
		right = config['side'] == 'right'
		if config['grid']:
			faint = QColor(colour)
			faint.setAlphaF(0.15)
			painter.setPen(QPen(faint, 1))
			for y, _ in marks:
				painter.drawLine(QLineF(rect.left(), y, rect.right(), y))
		painter.setPen(QPen(colour, 1))
		for y, text in marks:
			width = metrics.horizontalAdvance(text)
			x = rect.right() - inset - width if right else rect.left() + inset
			# the label sits on its mark: centred on the x-height, not the full line
			painter.drawText(QPointF(x, y + metrics.capHeight() / 2), text)


class Figure(NonInteractivePanel, tag=...):
	_default: str = None
	_margins: Margins
	dataValueRange: Optional[AxisMetaData] = None
	plotData: list[GraphItemData]
	isEmpty: bool = False
	_acceptsChildren: bool = False
	axisTransformed: AxisSignal

	boundingRect = QGraphicsRectItem.rect

	if TYPE_CHECKING:
		def scene(self) -> LevityScene: ...

	__exclude__ = {'geometry', 'movable', 'resizeable'}

	__defaults__ = {
		'margins':  ('0%', '10%', '0%', '10%'),
		'movable':  False,
		'geometry': ('0%', '0%', '100%', '100%'),
	}

	# Section Figure
	def __init__(self, graph: GraphPanel, surface: GraphProxy, **kwargs):
		self.plotData = []
		self.graph = graph
		self._transform = None
		self._lowerLimit = None
		self._upperLimit = None
		self._yAxis = None
		self._yAxisItem = None

		self.axisTransformed = AxisSignal(self)
		super(Figure, self).__init__(parent=graph)

		self.state = self.expandLayers(kwargs)
		self.setFlag(QGraphicsItem.ItemClipsChildrenToShape, not True)
		self.setFlag(QGraphicsItem.ItemClipsToShape, not True)

		self.resizeHandles.setParentItem(None)
		self.setFlag(QGraphicsItem.ItemHasNoContents, False)
		self.setFlag(self.GraphicsItemFlag.ItemSendsGeometryChanges, False)
		self.marginHandles = FigureHandles(self)
		self.marginHandles.setParentItem(self)
		self.setAcceptedMouseButtons(Qt.NoButton)
		self.marginHandles.hide()
		self.marginHandles.setZValue(1000)

		self.graph.proxy.addToGroup(self)
		self.graph.signals.resized.connect(self.parentResized)
		self.graph.timeframe.changed.connect(self.onAxisResized)
		self.marginHandles.signals.action.connect(self.onAxisResized)
		self.axisTransformed.connectSlot(self.onAxisTransform)
		self.axisTransformed.connectSlot(self.graph.onAxisChange)
		self.setAcceptHoverEvents(False)

	# self.setCacheMode(QGraphicsItem.ItemCoordinateCache)

	def itemChange(self, change: QGraphicsItem.GraphicsItemChange, value: Any) -> Any:
		if change is QGraphicsItem.ItemChildAddedChange:
			if isinstance(value, Plot):
				self.plotSurface.addToGroup(value)
		return super(Figure, self).itemChange(change, value)

	def highlightItem(self, item):
		for i in self.plotData:
			i.graphic.setOpacity(0.5)
		# i.graphic.highlight(False)
		item.graphic.setOpacity(1)
		item.graphic.setZValue(1000)

	def clearHighlight(self):
		for i in self.plotData:
			i.graphic.setOpacity(i.graphic.opacity)

	@property
	def log_repr(self) -> str:
		return f'{self.__class__.__name__}({self.name})'

	@cached_property
	def contextMenuFigure(self):
		return FigureMenu(self.graph, self)

	@cached_property
	def plotSurface(self) -> Surface:
		return Surface(self)

	@cached_property
	def annotationSurface(self) -> Surface:
		return Surface(self)

	# Section Figure Events

	@Slot(Axis)
	def onGraphItemUpdate(self, axis: Axis = None):
		"""Called by a child GraphItem when its value has changed so that it can notify the other children to update"""
		clearCacheAttr(self, 'marginRect')
		# self.axisTransformed.announce(axis)
		self.setRect(self.rect())
		self.graph.syncDisplay()

	@Slot(Axis)
	def onAxisTransform(self, axis: Axis):
		# Inform the graph that the axis has changed so that it can invalidate the timescale
		# eventually, further action should wait for the graph to announce the change
		clearCacheAttr(self, 'marginRect')
		self.graph.axisTransformed.announce(axis)

	@Slot(Axis)
	def onAxisResized(self, axis: Axis):
		clearCacheAttr(self, 'marginRect')
		self.axisTransformed.announce(axis, instant=True)

	@Panel.parent.getter
	def parent(self) -> GraphPanel:
		parent = self.parentItem()
		graph = getattr(parent, 'graph', None)
		return graph or parent

	@property
	def figureTransform(self) -> QTransform:
		transform = QTransform()
		transform.translate(0, self.graph.height())
		transform.scale(1, -1)
		xScale = self.graph.width()
		yScale = self.graph.height()
		transform.scale(xScale, yScale)
		marginTransform = self._marginTransform()
		return transform * marginTransform * self.graph.transform()

	def _marginTransform(self) -> QTransform:
		"""Where the figure's margins and the graph's leave room for the plots, in the graph's own pixels.

		A margin written as a share is a share of the *graph*, not of whatever size this figure's rect has at the
		moment: on the display the figures' rects were still 0 high when the plots were first placed (a window
		with a device pixel ratio of 2), every share came out 0 px, and the plots were squeezed against the graph's
		top edge with their icons and labels cut off. Margins in absolute units are read as before.
		"""
		combined = self.margins + self.graph.margins
		height = float(self.graph.height())
		if height <= 0:
			return combined.asTransform()

		def edge(margins: Margins, side: str) -> float:
			part = getattr(margins, side)
			if part.absolute:
				return float(getattr(margins, 'absolute' + side.capitalize()))
			return float(part.value) * height

		top = edge(self.margins, 'top') + edge(self.graph.margins, 'top')
		bottom = edge(self.margins, 'bottom') + edge(self.graph.margins, 'bottom')
		return QTransform().translate(combined.absoluteLeft, top).scale(combined.relativeHorizontalSpan, round(1 - (top + bottom) / height, 3))

	def refresh(self):
		for plot in self.plotData:
			plot.refresh()

	@property
	def plots(self) -> List[GraphItemData]:
		return [i for i in self.plotData if i.hasData]

	@StateProperty(default=1.0)
	def opacity(self) -> float:
		return super().opacity()

	@opacity.setter
	def opacity(self, value):
		self.setOpacity(value)

	CASCADE_STEP = 0.10
	"""How far each cascade layer sits above the one below it, as a share of the plot height, unless the layer says."""

	@classmethod
	def expandLayers(cls, state) -> dict:
		"""A figure state with `layers:` turned into the plots it describes.

		`layers` is a spelling, not a property: it is expanded here, once, before the figure reads its state.
		An empty or absent list is dropped, so a preset that always writes `layers:` costs nothing.
		"""
		if not isinstance(state, Mapping) or 'layers' not in state:
			return state
		layers = state['layers']
		state = {k: v for k, v in state.items() if k != 'layers'}
		if layers:
			# The figure's plots are written at its own level (that is what `items` unwraps to), so the
			# layers join them there rather than under an `items:` key.
			state.update(cls._layersToItems(layers))
		return state

	@classmethod
	def _layersToItems(cls, layers: list) -> dict:
		"""The plots a `layers:` list describes, keyed by key, bottom layer first.

		The list is written bottom first (the reading order of a stack). The figure builds its plots from the end
		of this mapping (see `items`), so the top layer is added first and ends up behind: an empty one fades under
		the fill of the layer below instead of washing over it.
		"""
		items = {}
		for index, layer in enumerate(layers):
			if not isinstance(layer, Mapping) or 'key' not in layer:
				raise ValueError(f'a layer needs a key, not {layer!r}')
			key = str(layer['key'])
			plot = dict(layer.get('plot') or {})
			plot.setdefault('type', 'plot')
			plot.setdefault('weight', layer.get('weight', 0.45))
			plot.setdefault('opacity', layer.get('opacity', 0.85))
			fill = layer.get('fill', {'opacity': 0.22, 'fade': True})
			if fill:
				plot.setdefault('fill', fill)
			if (colour := layer.get('color') or layer.get('gradient')) is not None:
				plot.setdefault('gradient' if layer.get('gradient') else 'color', colour)
			plot['cascade'] = layer.get('offset', round(index * cls.CASCADE_STEP, 3))
			entry = {k: v for k, v in layer.items() if k not in ('key', 'color', 'gradient', 'offset', 'weight', 'opacity', 'fill')}
			entry.pop('z', None)  # where a layer sits is the cascade's business, not the file's
			entry['plot'] = plot
			items[key] = entry
		return items

	@StateProperty(unwrap=True, sortOrder=-1, sort=True, sortKey=lambda item: item[1].z)
	def items(self) -> Dict[CategoryItem, GraphItemData] | dict:
		return {plot.key: plot for plot in reversed(self.plotData)}

	@items.setter
	def items(self, items: dict[str, dict]):
		existing = self.plotData[:]
		items = reversed(tuple(items.items()))
		for itemKey, item in items:
			item['key'] = itemKey
			ns = SimpleNamespace(**item)
			match existing:
				case [GraphItemData(key=ns.key) as graphItem, *rest]:
					existing.remove(graphItem)
					graphItem.state = item
				case _:
					self.addItem(**item)
		for item in existing:
			self.removeItem(item)

	@items.decode
	def items(value: List[dict]) -> dict:
		return {i['figure']: i for i in value}

	@StateProperty(key='figure', sortOrder=0)
	def sharedKey(self) -> CategoryItem:
		# The name the dashboard gave this figure wins over the one its keys spell out. Without that, a save wrote
		# `temperatureDewpoint` for every figure plotted on the dew point - `sky` and `arrows` both came back under
		# the same name as the temperature figure, and only one of the three could draw.
		if (named := self.__dict__.get('_figureName')) is not None:
			return named
		keys = [i.key for i in self.plotData]
		if not keys:
			return CategoryItem('figure')  # asked before its plots are built
		i = keys.pop()
		for key in keys:
			i = i & key
		return i

	@sharedKey.setter
	def sharedKey(self, value: CategoryItem | str):
		self._figureName = value if isinstance(value, CategoryItem) else CategoryItem(str(value))

	@sharedKey.decode
	def sharedKey(value) -> CategoryItem:
		return value if isinstance(value, CategoryItem) else CategoryItem(str(value))

	@sharedKey.encode
	def sharedKey(value: CategoryItem):
		return value.name

	@StateProperty(key='y-axis', default=None, allowNone=True, sortOrder=-3)
	def yAxis(self) -> Optional[dict]:
		"""Round values down one edge of the figure, at the height each stands at on the plot.

		`{side: left, ticks: 4, format: '{:.0f}°', size: 12, color: '#888', grid: true, inset: 4}`.
		`side` is `left` or `right`. `ticks` is about how many marks to show (the step is a round one,
		so 0 to 100 asked for 4 gives 0, 50, 100), or a list of the values to mark. `format` is a
		format spec (`'{:.0f}°'`, `.1f`); with none the digits follow the step. `size` is pixels,
		`color` any colour (default the text colour, dimmed), `grid` draws a faint line across at
		each mark, `inset` is the gap to the edge in pixels. `y-axis: true` takes every default.
		"""
		return self._yAxis

	@yAxis.setter
	def yAxis(self, value: Optional[dict]):
		self._yAxis = value
		item = self._yAxisItem
		if value is None:
			if item is not None:
				item.release()
				self._yAxisItem = None
		elif item is None:
			self._yAxisItem = YAxisLabels(self, value)
		else:
			item.configure(value)

	@yAxis.decode
	def yAxis(value) -> Optional[dict]:
		if value in (None, False):
			return None
		if value is True:
			return dict(Y_AXIS_DEFAULTS)
		if not isinstance(value, Mapping):
			raise ValueError(f'y-axis takes a mapping or true, not {value!r}')
		unknown = set(value) - set(Y_AXIS_DEFAULTS)
		if unknown:
			raise ValueError(f'y-axis has no {sorted(unknown)}; it takes {sorted(Y_AXIS_DEFAULTS)}')
		config = {**Y_AXIS_DEFAULTS, **value}
		if config['side'] not in ('left', 'right'):
			raise ValueError(f"y-axis side is left or right, not {config['side']!r}")
		ticks = config['ticks']
		if isinstance(ticks, (list, tuple)):
			config['ticks'] = [float(v) for v in ticks]
		elif not isinstance(ticks, int) or isinstance(ticks, bool) or ticks < 1:
			raise ValueError(f'y-axis ticks is a count of 1 or more or a list of values, not {ticks!r}')
		return config

	@yAxis.encode
	def yAxis(value: Optional[dict]) -> Optional[dict]:
		if value is None:
			return None
		return {k: v for k, v in value.items() if v != Y_AXIS_DEFAULTS.get(k)} or True

	@StateProperty(key='rule', default=None, allowNone=True, sortOrder=-3)
	def rule(self) -> Optional[dict]:
		"""One faint line across the figure at a value: `{at: 0, color: $faint, opacity: 0.35, weight: 0.3}`.

		A horizon on an altitude graph, a zero line under a trace. `at` is in the figure's own units; the
		line follows the axis. `color` defaults to a faint theme colour, `opacity` to 0.35, `weight` to 0.3.
		"""
		return getattr(self, '_rule', None)

	@rule.setter
	def rule(self, value):
		self._rule = value
		item = getattr(self, '_ruleItem', None)
		if not value:
			if item is not None:
				item.release()
				self._ruleItem = None
		elif item is None:
			self._ruleItem = FigureRule(self, value)
		else:
			item.configure(value)

	@rule.decode
	def rule(value) -> Optional[dict]:
		if value in (None, False):
			return None
		if isinstance(value, (int, float)) and not isinstance(value, bool):
			value = {'at': value}
		if not isinstance(value, Mapping) or 'at' not in value:
			raise ValueError(f'rule takes a value or a mapping with `at`, not {value!r}')
		return {
			'at':      float(value['at']),
			'color':   value.get('color', '$faint'),
			'opacity': clamp(float(value.get('opacity', 0.35)), 0.0, 1.0),
			'weight':  clamp(float(value.get('weight', 0.3)), 0.1, 10.0),
		}

	@StateProperty(key='max', sortOrder=-2, default=inf)
	def upperLimit(self) -> float:
		return self._upperLimit if self._upperLimit is not None else inf

	@upperLimit.setter
	def upperLimit(self, value: float):
		self._upperLimit = value

	@StateProperty(key='min', sortOrder=-1, default=-inf)
	def lowerLimit(self) -> float:
		return self._lowerLimit if self._lowerLimit is not None else -inf

	@lowerLimit.setter
	def lowerLimit(self, value: float):
		self._lowerLimit = value

	@StateProperty(after=onGraphItemUpdate)
	def margins(self) -> Alignment:
		pass

	def debugBreak(self):
		a = self.plotData[0]

	def setParentItem(self, parent: GraphPanel):
		if self.parentItem() is parent:
			return
		elif self.parentItem() is not None:
			i = self.parentItem().figures.index(self)
			self.parentItem().figures.pop(i)
		super(Figure, self).setParentItem(parent)

	def dragEnterEvent(self, event: QGraphicsSceneDragDropEvent):
		if event.mimeData().hasFormat('application/graph-feature'):
			event.accept()
		else:
			event.ignore()
		super(Figure, self).dragEnterEvent(event)

	@property
	def figureMaxStart(self) -> datetime:
		return max((item.timeframe.min for item in self.plotData if item.hasData), default=self.graph.timeframe.start)

	@property
	def figureMinStart(self) -> datetime:
		return min((item.timeframe.min for item in self.plotData if item.hasData), default=self.graph.timeframe.start)

	@property
	def figureEnd(self) -> datetime:
		return max((item.timeframe.max for item in self.plotData if item.hasData), default=self.graph.timeframe.end)

	@property
	def figureMaxEnd(self) -> datetime:
		return max((item.timeframe.max for item in self.plotData if item.hasData), default=self.graph.timeframe.end)

	@property
	def figureMinEnd(self) -> datetime:
		return min((item.timeframe.max for item in self.plotData if item.hasData), default=self.graph.timeframe.end)

	@property
	def figureTimeRangeMin(self) -> timedelta:
		return self.figureMinEnd - self.figureMaxStart

	@property
	def figureTimeRangeMax(self) -> timedelta:
		return self.figureMaxEnd - self.figureMinStart

	@property
	def figureTimeRangeMaxMin(self) -> timedelta:
		return self.figureMinEnd - self.figureMinStart

	@property
	def contentsWidth(self) -> float:
		if self.plotData:
			return self.figureTimeRangeMax.total_seconds() * self.graph.pixelsPerSecond
		return self.frameRect.width()

	@property
	def contentsX(self) -> float:
		return self.graph.timeframe.lookback.total_seconds() * self.graph.pixelsPerSecond

	def setRect(self, rect: QRectF):
		rect.setWidth(self.contentsWidth)
		rect.moveLeft(self.contentsX)
		diff = self.rect().size() - rect.size()
		super().setRect(rect)

		# TODO: move this announcement to the graph
		axis = Axis.Neither
		if diff.width():
			axis |= Axis.Horizontal
		if diff.height():
			axis |= Axis.Vertical
		self.axisTransformed.announce(axis)

	@property
	def contentsRect(self) -> QRectF:
		rect = super(Figure, self).contentsRect
		rect.setWidth(self.contentsWidth)
		rect.moveLeft(self.contentsX)
		return rect

	def visibleRect(self) -> QRectF:
		return self.parentItem().visibleRect()

	@property
	def marginPosition(self) -> QPointF:
		return self.frameRect.topLeft()

	@property
	def frameRect(self):
		rect = self.parent.rect()
		return rect

	def width(self):
		return self.parent.width()

	def height(self):
		return self.parent.height()

	@cached_property
	def dataValueRange(self) -> AxisMetaData:
		return AxisMetaData(self)

	@property
	def name(self) -> str:
		return str(self.sharedKey.name)

	def __repr__(self):
		return f'Figure({self.name}{{{len(self.plotData)}}})'

	def addItem(self, key: CategoryItem, zOrder: Optional[int] = None, *args, **kwargs):
		cls = kwargs.pop('class', GraphItemData)

		item = cls(parent=self, key=key, **kwargs)

		# A figure that says where a line sits (`layers:`) keeps its order; otherwise each line joins on top.
		if 'z' not in kwargs:
			item.z = len(self.plotData)
		self.plotData.append(item)
		return item

	def removeItem(self, item: GraphItemData):
		try:
			self.plotData.remove(item)
		except ValueError:
			pass
		# plotData is bookkeeping; the graphic is what actually paints. Dropping
		# only the former left the old path parented to the figure and still
		# drawing - the phantom second precipitation line that appears after a
		# backend restart swaps containers out from under the figure.
		#
		# setParentItem(None) alone is not enough: an unparented item stays in
		# the scene as a root item and keeps painting. It has to leave the scene
		# too. Re-adding is safe - the figure setter reparents immediately after
		# calling this, which puts it back.
		if (graphic := getattr(item, '_graphic', None)) is not None:
			itemLifetime.dispose(graphic)

	def ensureFramed(self):
		self.setPos(self.clampPoint(self.pos()))

	def clampPoint(self, value):
		maxX = -self.contentsX
		maxY = self.graph.rect().bottom() - self.rect().height()
		minX = self.graph.rect().right() - self.contentsWidth - self.contentsX
		x = clamp(value.x(), minX, maxX)
		y = clamp(value.y(), 0, maxY)
		# if x != value.x():
		# 	elasticValue = self.elasticCap(value.x(), minX, maxX)
		# rubberband scroll while dragging
		# if self.scene().clicked and value.x() != x:
		# 	self.elasticTransform(x, value.x())
		value.setX(x)
		value.setY(y)
		return value

	def elasticCap(self, m, M, v):
		"""My pathetic attempt to make a 'rubberband' scroll effect."""

		def elastic(x, xLimit):
			return xLimit - (xLimit * np.ma.log(xLimit / x))

		# return xLimit * np.ma.log(xLimit / x)
		if v > M:
			m = int(M)
			M = elastic(v, M)
		elif v < m:
			m = elastic(v, m)
		return min(max(m, v), M)

	@property
	def pixels_per_unit(self) -> float:
		return float(self.dataValueRange.range / (self.margins.absoluteVerticalSpan or 1))

	@property
	def units_per_pixel(self) -> float:
		return float(self.margins.absoluteVerticalSpan / (self.dataValueRange.range or 1))

	@property
	def unit_pixel(self) -> float:
		return float(self.dataValueRange.range / (self.margins.absoluteVerticalSpan or 1))

# Section .paint
# def paint(self, painter, option, widget):
# 	pen = painter.pen()
# 	colors = QColor(Qt.red)
# 	pen.setColor(colors)
# 	painter.setPen(pen)
# 	colors.setAlpha(20)
# 	painter.setBrush(colors)
# 	painter.drawRect(self.rect().adjusted(1, 1, -1, -1))


# Section Menus


class GraphMenu(BaseContextMenu):
	graph: GraphPanel
	figures: QMenu

	def __init__(self, graph: GraphPanel):
		self.graph = graph
		super(GraphMenu, self).__init__(graph)
		self.opacityState = {}
		self.adjustSize()
		self.aboutToShow.connect(self.getOpacities)
		self.aboutToHide.connect(self.restoreOpacity)

	def uniqueItems(self):
		self.figures = self.addMenu('Figures')
		for figure in reversed(self.graph.figures):
			self.figures.addMenu(figure.contextMenuFigure)
			figure.contextMenu.parentMenu = self
		self.figures.adjustSize()
		sizeHint = self.figures.sizeHint()
		width = sizeHint.width()
		self.figures.setFixedWidth(width + 20)

	def clearHighlight(self):
		self.graph.clearHighlight()
		for figure in reversed(self.graph.figures):
			figure.clearHighlight()

	def getOpacities(self):
		self.opacityState = {}
		for figure in self.graph.figures:
			figureOpacity = {figure: figure.opacity}
			for item in figure.plotData:
				figureOpacity[item] = item.graphic.opacity
			self.opacityState[figure] = figureOpacity

	def restoreOpacity(self, figure: Figure = None):
		opacity = self.opacityState
		if figure in opacity:
			items = opacity[figure]
			for item, value in items.items():
				if isinstance(item, GraphItemData):
					item.graphic.opacity = value
		else:
			for figure, items in opacity.items():
				for item, value in items.items():
					if isinstance(item, GraphItemData):
						item.graphic.opacity = value
					else:
						item.opacity = value
			self.opacityState = {}


class FigureMenu(QMenu):
	parent_graph: GraphPanel
	parent_menu: GraphMenu
	figure: Figure
	figureItems: List[GraphItemData]

	def __init__(self, parent_graph: GraphPanel, figure: Figure):
		super(FigureMenu, self).__init__()
		self.items = []
		self.parent_graph = parent_graph
		self.figure = figure
		title = joinCase(figure.name, valueFilter=str.title)
		self.setTitle(title)
		self.updateItems()
		self.addSeparator()
		marginAction = self.addAction('Edit Margin', self.editMargins)
		self.adjustSize()
		sizeHint = self.sizeHint()
		width = sizeHint.width()
		self.setFixedWidth(width + 20)
		self.setSeparatorsCollapsible(True)
		self.aboutToShow.connect(self.highlight)
		self.aboutToHide.connect(self.restoreOpacity)

		self.panelItems = figure.contextMenu
		self.panelItems.setTitle('Panel Menu')
		self.panelItems.figure = figure

		self.insertMenu(self.actions()[-1], self.panelItems)

		if self.items:
			self._currentItem = self.items[0].item
		else:
			self._currentItem = None

	def restoreOpacity(self):
		if parentMenu := getattr(self, 'parent_menu', None):
			parentMenu.restoreOpacity(self.figure)

	def highlight(self):
		self.parent_graph.highlightFigure(self.figure)

	@property
	def parent_menu(self) -> GraphMenu:
		return self.parent_graph.contextMenu

	def updateItems(self):
		items = [GraphItemMenu(parent=self, item=item) for item in reversed(self.figure.plotData)]
		self.items = items
		if len(items) > 1:
			for item in items:
				self.addSection(item.title())
				if platform.system() == 'Darwin':
					title = self.addAction(item.title())
					title.setEnabled(False)
				for action in item.actions():
					self.addAction(action)
		elif items:
			item = items[0]
			for action in item.actions():
				self.addAction(action)

	def editMargins(self):
		self.figure.scene().clearFocus()
		self.figure.marginHandles.setEnabled(True)
		self.figure.marginHandles.setVisible(True)
		self.figure.marginHandles.updatePosition()
		self.figure.marginHandles.setFocus()

	def mouseMoveEvent(self, event):
		menuItem = self.actionAt(event.pos())
		if menuItem and self.panelItems is not menuItem.menu() and (parent := menuItem.parent()) is not self and parent is not self._currentItem:
			self._currentItem.figure.highlightItem(parent.item)
			self._currentItem = parent.item
		super(FigureMenu, self).mouseMoveEvent(event)


class TimeseriesSourceMenu(SourceMenu):

	def __init__(self, parent_menu, item):
		self.item = item
		self.source_actions: Dict[Plugin, QAction] = {}
		super(TimeseriesSourceMenu, self).__init__(parent_menu)

	def updateItems(self):
		for source in self.sources:
			if (action := self.source_actions.get(source, None)) is None:
				action = self.addSource(source)
			action.setEnabled(source.running)
			action.setChecked(action.source is self.item.currentSource)

	def __contains__(self, item: Plugin | QAction):
		if isinstance(item, Plugin):
			return item in self.source_actions
		elif isinstance(item, QAction):
			return item in self.actions()
		else:
			return False

	@property
	def sources(self):
		# Enumerate the sources actually holding data for this key, not the
		# local plugin registry: in mode=remote local plugins are loaded but
		# never started (see PySide/__init__.py's start()), so they hold no
		# containers and `hasTimeseriesFor` was False for every one of them -
		# leaving this menu empty and giving no way to see which source a
		# graph was using. The dispatcher's container is populated in both
		# modes, and its `.source` is the same object `currentSource`
		# returns, so the checkmark matches too.
		key = self.parent_menu.item.key
		if key is None:
			return []
		container = LevityDashboard.get_container(key, None)
		if container is None:
			return []
		return [c.source for c in container.values() if c.isForecast or c.isTimeseries]

	def addSource(self, source):
		name = source.name
		self.source_actions[source] = action = self.addAction(name, partial(self.changeSource, source))
		action.source = source
		action.setCheckable(True)
		self.group.addAction(action)
		return action

	# action.setChecked(k == self.item.currentSource)

	def changeSource(self, source):
		self.item.changeSource(source)
		self.source_actions[source].setChecked(True)


class GraphItemMenu(QMenu):
	parent: FigureMenu
	item: GraphItemData

	def __init__(self, parent: FigureMenu, item: GraphItemData):
		super().__init__(parent)
		self.parent = parent
		self.item = item
		title = joinCase(str(item.key.name), valueFilter=str.title)
		if len(stripedTitle := title.replace(parent.title(), '')) > 3:
			title = stripedTitle.strip()
		self.setTitle(title)

		self.sources = TimeseriesSourceMenu(self, item)
		self.addMenu(self.sources)

		labeledAction = self.addAction('Labeled', self.toggleLabeled)
		labeledAction.setCheckable(True)
		labeledAction.setChecked(item.labels.enabled)

		visibleAction = self.addAction('Visible', self.toggleVisible)
		visibleAction.setCheckable(True)

		smoothAction = self.addAction('Smoothing', self.toggleSmooth)
		smoothAction.setCheckable(True)
		smoothAction.setChecked(item.smooth)

	def toggleLabeled(self):
		self.item.labels.enabled = not self.item.labels.enabled

	def toggleVisible(self):
		val = self.item.graphic.isVisible()
		self.item.graphic.setVisible(not val)

	def toggleSmooth(self):
		self.item.smooth = not self.item.smooth
