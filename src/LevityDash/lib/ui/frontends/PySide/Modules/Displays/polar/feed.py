"""A key's timeseries as plain numbers, for items that draw a whole series at once.

`valuesource.KeySource` gives one current value; a polar plot needs the series behind it. The
dispatcher's container holds that as a `MeasurementTimeSeries`, filled lazily and refreshed on its
own signal. `SeriesFeed` waits for a container that has one, reads it into ``(time, number)``
pairs on the GUI thread and calls ``onChange`` after every refresh, so the item never touches a
plugin's objects from a worker.
"""
from datetime import timedelta
from typing import Callable, Dict, Optional

from PySide6.QtCore import QObject, Slot

from LevityDash import LevityDashboard
from LevityDash.lib.log import LevityPluginLog
from LevityDash.lib.plugins.categories import CategoryItem
from LevityDash.lib.plugins.expressions import Expression, ExpressionError
from LevityDash.lib.plugins.plugin import AnySource
from LevityDash.lib.plugins.utils import Request
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.polar.series import Series, derive, number
from LevityDash.lib.utils.shared import now as localNow

__all__ = ['Series', 'SeriesFeed', 'DerivedFeed', 'openFeed', 'openValue', 'openCurrent', 'installStandIn', 'standIn']

log = LevityPluginLog.getChild('PolarFeed')

# The span a mode=remote fetch asks for (RemoteContainer reads it as `wireTimeseriesPeriod`). The same as a
# graph's (Graph.py), since the two share one series: without it a polar plot asked for the wire's +-3 h, and
# whether `window: today` had its day depended on whether a graph on the same key had asked first.
_WIRE_FETCH_LOOKBACK = timedelta(days=-2)
_WIRE_FETCH_HORIZON = timedelta(days=16)


class SeriesFeed(QObject):
	"""Reads one key's series and says when it changes. `close()` lets go."""

	def __init__(self, key: str, onChange: Callable[[], None]):
		super().__init__()
		self.key = CategoryItem(key)
		self._onChange = onChange
		self._closed = False
		self._timeseries = None
		self._series = Series()
		self._multi = LevityDashboard.get_container(self.key)
		self._multi.getPreferredSourceContainer(self, AnySource, self._attach, timeseriesOnly=True)
		self._multi.onRankChange(self.reconsiderSource)

	_fetching = False
	_connected = None

	def _fetched(self):
		self._fetching = False
		self.reconsiderSource()

	def reconsiderSource(self, reason=None):
		"""Follow the ranked source's series once it has one, having started on whichever answered first."""
		try:
			if self._closed or self._timeseries is None:
				return
			container = self._multi.getTimeseries(AnySource, strict=False, fetched=False)
			timeseries = getattr(container, 'timeseries', None)
			if container is not None and timeseries is None and container is not self._connected:
				if not self._fetching:
					self._fetching = True
					container.prepare_for_ts_connection(Request(self, self._fetched))
				return
			if reason:
				log.warning(f'polar: {self.key} re-check after {reason}: ranked is {container!r}{" (same)" if timeseries is self._timeseries else ""}')
			if timeseries is None or timeseries is self._timeseries:
				return
			log.warning(f'polar: {self.key} moves to the ranked source {container!r}')
			try:
				self._timeseries.signals.disconnectSlot(self.changed)
			except Exception:
				pass
			self._timeseries = None
			self._attach()
		except Exception:
			log.warning(f'polar: {self.key} could not move to the ranked source', exc_info=True)

	@property
	def series(self) -> Series:
		return self._series

	@property
	def wireTimeseriesPeriod(self) -> tuple[timedelta, timedelta]:
		return _WIRE_FETCH_LOOKBACK, _WIRE_FETCH_HORIZON

	def _attach(self):
		if self._closed or self._timeseries is not None:
			return
		container = self._multi.getTimeseries()
		timeseries = getattr(container, 'timeseries', None)
		self._connected = container if timeseries is not None else None
		if timeseries is None:
			log.warning(f'polar: {self.key} has no timeseries yet; the plot stays empty')
			return
		with timeseries.signals as signal:
			if not signal.connectSlot(self.changed):
				log.warning(f'polar: could not follow {self.key}')
				return
		self._timeseries = timeseries
		self.changed()
		# A plot built before the log was restored has only live points; this adds the stored ones for the window,
		# off the UI thread (idempotent, and a no-op in mode=remote).
		backfill = getattr(container, 'backfillInBackground', None)
		if backfill is not None:
			backfill()

	@Slot()
	def changed(self, *args):
		if self._closed or self._timeseries is None:
			return
		times, values, raw, unit, cls = [], [], [], '', None
		for item in self._timeseries.list:
			value = number(item.value)
			if value is None:
				continue
			if cls is None:
				cls = type(item.value)
				unit = str(getattr(item.value, 'unit', '') or '')
			times.append(item.timestamp)
			values.append(value)
			raw.append(item.value)
		try:
			current = number(self._multi.value.now.value)
		except (AttributeError, ValueError):
			current = None
		self._series = Series(times, values, unit, current, cls, raw)
		try:
			self._onChange()
		except RuntimeError:
			# The item was deleted (a dashboard reload) and this feed outlived it.
			self.close()

	def close(self):
		self._closed = True
		if self._timeseries is not None:
			try:
				self._timeseries.signals.disconnectSlot(self.changed)
			except Exception:
				pass
			self._timeseries = None


class DerivedFeed:
	"""A series computed from an expression: `temperature - dewpoint` as a whole series, not one value.

	A computed key (`lib/plugins/computed.py`) holds one current value and no history, which is right for
	a gauge and useless for a plot. This opens a feed for every key the expression reads and evaluates it
	at every sample time (`series.derive`), again whenever an input changes.
	"""

	def __init__(self, expression: Expression, onChange: Callable[[], None], openInput: Callable[[str, Callable[[], None]], object]):
		self.key = expression.text
		self._expression = expression
		self._onChange = onChange
		self._closed = False
		self._failed: Optional[str] = None
		self._series = Series()
		self._inputs: Dict[CategoryItem, object] = {}
		for key in expression.inputKeys:
			self._inputs[key] = openInput(str(key), self._inputChanged)
		self._inputChanged()

	@property
	def series(self) -> Series:
		return self._series

	def _inputChanged(self):
		if self._closed or len(getattr(self, '_inputs', ())) < len(self._expression.inputKeys):
			return  # still opening the inputs: one derive once they are all there
		try:
			self._series = derive(self._expression, {key: feed.series for key, feed in self._inputs.items()}, localNow())
			self._failed = None
		except ExpressionError as error:
			self._series = Series()
			if self._failed != str(error):
				self._failed = str(error)
				log.warning(f'polar {self._expression.text!r}: {error}; it shows no data')
		try:
			self._onChange()
		except RuntimeError:
			self.close()

	def close(self):
		self._closed = True
		for feed in self._inputs.values():
			feed.close()
		self._inputs = {}


_standIn: Optional[Callable[[str, Callable[[], None]], object]] = None


def installStandIn(opener: Optional[Callable[[str, Callable[[], None]], object]]) -> None:
	"""Answer every plain-key feed from `opener` (Studio's made-up data); None puts the dispatcher back."""
	global _standIn
	_standIn = opener


def standIn() -> Optional[Callable[[str, Callable[[], None]], object]]:
	"""The stand-in now installed, so a window can tell whether it is still the one answering."""
	return _standIn


def _openKey(key: str, onChange: Callable[[], None]):
	return _standIn(key, onChange) if _standIn is not None else SeriesFeed(key, onChange)


def openFeed(text: str, onChange: Callable[[], None]):
	"""A feed for a key or an expression over keys. Raises `ExpressionError` for text that is neither."""
	expression = Expression.parse(text)
	if expression.plainKey is not None:
		return _openKey(str(expression.plainKey), onChange)
	return DerivedFeed(expression, onChange, _openKey)


class ValueFeed:
	"""One current number for a key or an expression: a value source on the GUI thread, or a stand-in's last sample."""

	def __init__(self, text: str, onChange: Callable[[Optional[float]], None]):
		self._onChange = onChange
		self._source = None
		self._input = None
		if _standIn is not None:
			self._input = _standIn(text, lambda: self._emit(self._input.series.now if self._input else None))
			self._emit(self._input.series.now)
			return
		from LevityDash.lib.valuesource import openValueSource
		self._source = openValueSource(text, 'polar direction', 'the carousel stays empty')
		if self._source is not None:
			self._source.subscribe(self._emit)
			self._emit(self._source.get())

	def _emit(self, value) -> None:
		if value is None:  # the key lost its reading
			self._onChange(None)
			return
		number_ = number(value)
		if number_ is not None:
			self._onChange(number_)

	def close(self) -> None:
		source, self._source = self._source, None
		if source is not None and hasattr(source, 'release'):
			source.release()
		if self._input is not None:
			self._input.close()
			self._input = None


class CurrentFeed:
	"""The current value of one key as the source holds it (a number, a measurement or text), not forced to a number.

	A value source in the app, the stand-in's last sample in the Studio. ``onChange`` gets each new value."""

	def __init__(self, key: str, onChange: Callable[[object], None]):
		self._onChange = onChange
		self._source = None
		self._input = None
		if _standIn is not None:
			self._input = _standIn(key, lambda: self._onChange(self.get()))
			return
		from LevityDash.lib.valuesource import openValueSource
		self._source = openValueSource(key, 'polar radar', 'the radar shows nothing for it')
		if self._source is not None:
			self._source.subscribe(self._onChange)

	def get(self):
		if self._input is not None:
			return self._input.series.now
		return self._source.get() if self._source is not None else None

	@property
	def opened(self) -> bool:
		return self._input is not None or self._source is not None

	def close(self) -> None:
		source, self._source = self._source, None
		if source is not None and hasattr(source, 'release'):
			source.release()
		if self._input is not None:
			self._input.close()
			self._input = None


def openCurrent(key: str, onChange: Callable[[object], None]) -> CurrentFeed:
	"""A live raw value for a plain key; ``onChange`` gets each new one. `close()` lets go."""
	return CurrentFeed(key, onChange)


def openValue(text: str, onChange: Callable[[float], None]) -> ValueFeed:
	"""A live number for a key or an expression; ``onChange`` gets each new one. `close()` lets go."""
	return ValueFeed(text, onChange)
