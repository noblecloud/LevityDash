import copy
from math import isfinite
from datetime import timedelta, datetime

from LevityDash.lib.config import userConfig
from functools import cached_property, partial
from numbers import Number
from time import monotonic, process_time
from typing import Any, Iterable, Type, Dict

from PySide6.QtCore import QByteArray, QMimeData, Qt, QTimer, QRectF, Slot, QPointF
from PySide6.QtGui import QDrag, QFocusEvent, QFont, QFontMetricsF, QPainter, QPixmap, QTransform
from PySide6.QtWidgets import QApplication, QGraphicsItem, QGraphicsSceneMouseEvent, QStyleOptionGraphicsItem

from LevityDash import LevityDashboard
from LevityDash.lib.plugins.freshness import RefreshEstimator
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.DisplayBase import Display
from LevityDash.lib.ui.icons import fa as FontAwesome, getIcon, Icon
from LevityDash.lib.utils.shared import singleShotSafe, startTimerSafe, stopTimerSafe
from LevityDash.lib.utils.various import NoValue
from unitcorn.time_.time import Second
from LevityDash.lib.plugins.categories import CategoryItem
from LevityDash.lib.valuesource import openValueSource
from LevityDash.lib.plugins.expressions import Expression
from LevityDash.lib.plugins.places import identitiesAt, normalizePlace
from LevityDash.lib.plugins import Plugin, Container
from LevityDash.lib.plugins.plugin import AnySource, SomePlugin
from LevityDash.lib.plugins.dispatcher import MultiSourceContainer
from LevityDash.lib.ui.fonts import FontWeight
from LevityDash.lib.ui.frontends.PySide import UILogger as guiLog
from LevityDash.lib.ui.frontends.PySide.utils import DisplayType, mouseHoldTimer, DebugPaint, addRect
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.Label import NonInteractiveLabel as Label, TitleLabel
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.Text import Text
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.meter.scale import formatDuration, formatEscalate
from LevityDash.lib.ui.frontends.PySide.Modules.Handles.Resize import ResizeHandle
from LevityDash.lib.ui.frontends.PySide.Modules.Handles.Splitters import TitleValueSplitter, MeasurementUnitSplitter
from LevityDash.lib.ui.frontends.PySide.Modules.Menus import RealtimeContextMenu
from LevityDash.lib.ui.frontends.PySide.Modules.Panel import Panel
from LevityDash.lib.ui.Geometry import (
	getDPI, Size, LocationFlag, Alignment, AlignmentFlag, DisplayPosition, parseSize,
	RelativeFloat, size_px, Dimension
)
from LevityDash.lib.utils.shared import (
	disconnectSignal, Now, now, parse_bool, TitleCamelCase, Unset, connectSignal,
	clearCacheAttr, defer
)
from LevityDash.lib.stateful import StateProperty, Stateful
from LevityDash.lib.plugins.observation import RealtimeSource, ObservationValue, TimeseriesSource
from LevityDash.lib.wire.containers import RemoteObservationValue
from unitcorn import Measurement, auto as autoMeasurement, Length

qApp: QApplication

log = guiLog.getChild(__name__)

# ObservationValue (live mode) and RemoteObservationValue (mode=remote,
# lib/wire/containers.py) are unrelated classes - the wire stand-in
# deliberately doesn't subclass ObservationValue to avoid pulling in its
# schema/source/container-coupled constructor. Every place below that used
# to check isinstance(value, ObservationValue) alone silently fell through
# to the generic str(value) fallback for a wire-sourced value instead of
# unwrapping to the real unitcorn Measurement - hiding the separate unit
# box (hasUnit read false) while baking the unit into the value text anyway
# (str() on the wrapper delegates to the wrapped measurement's own __str__).
# Reproduced live: mode=remote's wind speed showed "3.6 mph" merged into the
# value box instead of "3.6" + a separate "mph" label.
_OBSERVATION_VALUE_TYPES = (ObservationValue, RemoteObservationValue)


class InvalidSource(Exception):
	pass


class RealtimeTitle(TitleLabel):
	parent: 'Realtime'

	__defaults__ = {}


class Connection(Stateful, tag=...):
	"""What a display reads: a key (or an expression) and the source it prefers.

	An item writes it as `connection: {key: ..., source: ...}`, as a bare
	`connection: <key>`, or flat as `key:` / `source:` on the item itself
	(`unwrap` on `Realtime.connection`). A connection holding only a key
	saves back as the short `key: <key>`.

	The state lives on the owning `Realtime`; this is the part of it a file
	can name. Setting a value here is setting it there.
	"""

	def __init__(self, owner: 'Realtime'):
		super().__init__()
		self.prep_init(kwargs={}, stateful_parent=owner, stateful_key='connection')
		self.owner = owner

	@StateProperty(key='key', sortOrder=0, singleVal=True)
	def key(self) -> CategoryItem:
		# A key at a `where` is scoped to a device while it runs; the file keeps
		# the key as written.
		if (getattr(self.owner, '_where', None) or getattr(self.owner, '_period', None)) and isinstance(text := getattr(self.owner, '_keyText', None), str):
			return CategoryItem(text)
		return getattr(self.owner, '_key', None)

	@key.setter
	def key(self, value):
		self.owner._openKey(value)

	@key.decode
	def key(self, value: str):
		# Keep the text: the setter decides whether it is a key or an expression.
		return value

	@key.encode
	def key(self, value) -> str:
		# Save what the file said: the expression text, not its computed key; and
		# under a `period:`, the key the period was written on.
		if getattr(self, 'owner', None) is not None and getattr(self.owner, '_period', None) and isinstance(written := getattr(self.owner, '_keyText', None), str):
			return written
		if (source := getattr(self.owner, '_keySource', None)) is not None:
			if (text := getattr(source, 'text', None)) is not None:
				return text
		return str(value)

	@StateProperty(key='where', sortOrder=2, default=None)
	def where(self) -> str | None:
		return getattr(self.owner, '_where', None)

	@where.setter
	def where(self, value):
		try:
			self.owner._where = normalizePlace(value)
		except ValueError as e:
			log.warning(f'Realtime panel where: {e}; ignoring it')
			self.owner._where = None

	@StateProperty(key='period', sortOrder=3, default=None)
	def period(self) -> str | None:
		return getattr(self.owner, '_period', None)

	@period.setter
	def period(self, value):
		self.owner._period = None if value is None else str(value)

	@StateProperty(key='using', sortOrder=4, default=None)
	def using(self) -> str | None:
		return getattr(self.owner, '_using', None)

	@using.setter
	def using(self, value):
		self.owner._using = None if value is None else str(value)

	@StateProperty(key='source', sortOrder=1, default=AnySource)
	def source(self) -> Plugin | SomePlugin:
		return getattr(self.owner, '_source', AnySource)

	@source.setter
	def source(self, value: Plugin):
		self.owner._source = value or AnySource

	@source.after
	def source(self):
		self.owner._reconnectToSource()

	@source.encode
	def source(value: Plugin) -> str:
		return getattr(value, 'name', 'any')

	@source.decode
	def source(self, value: str) -> Plugin | SomePlugin:
		source = LevityDashboard.plugins.get(value, AnySource)
		self.owner._preferredSourceName = value
		if source is None:
			log.info(f'{value} is not a valid source or the plugin is not Loaded')
		return source


class Realtime(Panel, tag='realtime'):
	_preferredSourceName: str
	_acceptsChildren = False
	key: CategoryItem
	_source: Plugin | SomePlugin
	_container: Container
	_key: CategoryItem

	__exclude__ = {'items'}

	__match_args__ = ('key',)

	__defaults__ = {
		'resizable': True,
		'movable':   True,
		'frozen':    False,
		'locked':    False,
	}

	@property
	def subtag(self) -> str:
		# A display that is not the plain kind of its `displayType` (a bar reports `gauge`) names itself.
		return getattr(self.display, 'subtag', None) or self.display.displayType.value

	@StateProperty(key='type')
	def type(self) -> str:
		"""`realtime.text`, `realtime.gauge`, `realtime.bar`, so a save loads back as the same display. Plain `realtime` picks the display from the key's data, which is wrong for a text over a time or a duration."""
		tag = type(self).__tag__
		subtag = self.subtag if tag == 'realtime' and getattr(self, 'display', None) is not None else None
		return f'{tag}.{subtag}' if subtag else tag

	@type.condition(method='get')
	def type(self, value: str) -> bool:
		return value not in {..., None, Stateful, 'Stateful'}

	# Section Realtime
	def __init__(self, parent: Panel, **kwargs):
		self.__connectedContainer: Container | None = None
		self.__pendingActions: Dict[int, Any] = {}
		super(Realtime, self).__init__(parent=parent, **kwargs)
		self.lastUpdate = None

		try:
			self.display.valueTextBox.marginHandles.surfaceProxy = self
			self.display.unitTextBox.marginHandles.surfaceProxy = self
			self.display.unitTextBox.resizeHandles.surfaceProxy = self
		except AttributeError:
			pass

		self.timeOffsetLabel.setEnabled(False)
		self.scene().view.loadingFinished.connect(self.onLoadFinished)

	@Slot()
	def onLoadFinished(self):
		if not self.__pendingActions:
			return
		for action in self.__pendingActions.values():
			action()

	def _init_defaults_(self):
		super()._init_defaults_()
		self.contentStaleTimer = QTimer(singleShot=True)
		self._refreshEstimator = RefreshEstimator()
		self.setFlag(self.GraphicsItemFlag.ItemIsSelectable, True)
		self.setAcceptHoverEvents(not True)
		self.setAcceptDrops(True)
		self._container = None
		self._placeholder = None
		self._source = AnySource

	def _init_args_(self, *args, **kwargs):
		if type(self) is Realtime:
			displayType = kwargs.pop('type', 'realtime.text')
			display = kwargs.pop('display')
			# .strip('realtime.') strips any of those *characters* from both
			# ends, not the literal prefix - for a bare value like "text" it
			# mangled the string down to nothing and crashed downstream in
			# DisplayType.__getitem__. removeprefix() is a no-op when the
			# prefix isn't present, so both "realtime.text" and "text" work.
			name = displayType.removeprefix('realtime.')
			# `bar` fuzzy-matches the bar *plot*; a meter bar is named outright.
			display['displayType'] = DisplayType.Bar if name == 'bar' else DisplayType[name]
			kwargs['display'] = display
		# A panel connects to its container once, when its key is first set, so a
		# `where:` has to be turned into a device before then (see `placeConnection`).
		flattenConnection(kwargs)
		if (placed := placeConnection(kwargs, LevityDashboard.plugins)) is not None:
			self.rememberPlace(*placed)
		if (timed := placePeriod(kwargs, LevityDashboard.plugins, placed[1] if placed else None)) is not None:
			self.rememberPeriod(*timed)
		super(Realtime, self)._init_args_(*args, **kwargs)

	def __repr__(self):
		try:
			keyName = self.key.name
		except AttributeError:
			keyName = 'NotKeyed'
		return f'Realtime(key={keyName}, display={self.display.displayType.value})'

	def __rich_repr__(self):
		yield 'value', self.container
		yield 'title', self.title_label
		yield from super().__rich_repr__()

	def __str__(self):
		try:
			return f'Realtime.{self.display.displayType.name}: {self.key.name}'
		except Exception:  # noqa: BLE001 - a log line must not break a load: `display` is still the unset class while the item is being built
			return f'Realtime: {getattr(getattr(self, "key", None), "name", "?")}'

	def hideTitle(self):
		self.splitter.hideTitle()

	def showTitle(self):
		self.splitter.showTitle()

	def toggleTitle(self):
		self.splitter.toggleTitle()

	def dragEnterEvent(self, event):
		event.accept()

	def dropEvent(self, event):
		if event.mimeData().hasFormat('text/plain'):
			self.key = event.mimeData().text()
			event.accept()

	def refresh(self):
		self.display.refresh()

	@cached_property
	def title_label(self):
		title = RealtimeTitle(self, stateKey=TitleValueSplitter.title)
		return title

	@cached_property
	def contextMenu(self):
		return RealtimeContextMenu(self)

	@cached_property
	def timeOffsetLabel(self):
		return TimeOffsetLabel(self)

	# A connection loads three ways: `key:` / `source:` on the item (this
	# property: `unwrap`, so the item's own keys feed the Connection), a bare
	# `connection: <key>`, or the nested `connection: {key, source}` (the next
	# one, load only). Save writes the flat form; a connection holding only a key
	# comes back as the short `key: <key>`.
	@StateProperty(key='key', sortOrder=0, match=True, unwrap=True, allowNone=False, default=Stateful, dependencies={'display', 'title', 'forecast'})
	def keyAndSource(self) -> Connection:
		if (connection := getattr(self, '_connection', None)) is None:
			connection = self._connection = Connection(self)
		return connection

	@keyAndSource.setter
	def keyAndSource(self, value: Connection):
		self._connection = value

	@keyAndSource.factory
	def keyAndSource(self) -> Connection:
		return Connection(self)

	@StateProperty(key='connection', sortOrder=0, allowNone=False, default=Stateful, dependencies={'display', 'title', 'forecast'})
	def connection(self) -> Connection:
		return self.keyAndSource

	@connection.setter
	def connection(self, value: Connection):
		self._connection = value

	@connection.condition(method='get')
	def connection(self) -> bool:
		return False

	@connection.factory
	def connection(self) -> Connection:
		return Connection(self)

	@property
	def key(self) -> CategoryItem:
		return getattr(self, '_key', None)

	@key.setter
	def key(self, value):
		self.connection.key = value

	#: `where:` as written, and the key as written. The loader resolves `where` to
	#: a device before the panel is built (`placeConnection`), so the panel's own
	#: key is scoped to that device while the file keeps both as written.
	_where = None
	_keyText = None

	def rememberPlace(self, where: str, written):
		"""Keep `where:` and the key as the file wrote them (see `placeConnection`)."""
		self._where, self._keyText = where, written

	#: `period:` and `using:` as written (see `placePeriod`).
	_period = None
	_using = None

	def rememberPeriod(self, period: str, using: str | None, written):
		"""Keep `period:`, `using:` and the key as the file wrote them (see `placePeriod`)."""
		self._period, self._using = period, using
		if self._keyText is None:
			self._keyText = written

	def _openKey(self, value):
		#! self.display can not be accessed here
		source = None
		if isinstance(value, str):
			# A value source: a plain key, or an expression published as a computed key.
			# Open it through `openValueSource` - the one lookup the Studio's stand-in
			# replaces (`lib/valuesource.py`) - rather than reaching for
			# `acquireValueSource`/`KeySource` directly, which would leave a Realtime
			# panel outside that path. The source carries the acquire an expression
			# needs (a plain key registers nothing) and the text `encode` writes back.
			source = openValueSource(value, label='Realtime panel key', effect='it shows no value')
			key = getattr(source, 'key', None)
			value = key if key is not None else CategoryItem(value)
		if value == getattr(self, '_key', None):
			if (release := getattr(source, 'release', None)) is not None:
				release()
			return
		self._releaseKeySource()
		self._keySource = source
		self._key = value
		container = LevityDashboard.get_container(value)

		if self.title_label.allowDynamicUpdate():
			if self.title_label.isEnabled():
				self.title_label.textBox.setTextAccessor(lambda: container.title)
			else:
				self.title_label.textBox.setTextAccessor(None)
		else:
			self.title_label.textBox.updateText()
		# self.title_label.textBox.refresh()
		self.container = container

	def _releaseKeySource(self):
		if (source := getattr(self, '_keySource', None)) is not None:
			self._keySource = None
			if (release := getattr(source, 'release', None)) is not None:
				release()

	def delete(self):
		try:
			self.disconnectRealtime()
		except ValueError:
			pass
		self._releaseKeySource()
		# A gauge's markers and fill hold value sources of their own.
		if (release := getattr(getattr(self, 'display', None), 'releaseSources', None)) is not None:
			release()
		super().delete()

	@property
	def source(self) -> Plugin | SomePlugin:
		return getattr(self, '_source', AnySource)

	@source.setter
	def source(self, value: Plugin):
		self.connection.source = value

	def _reconnectToSource(self):
		new_container = self.container.get(self._source, None)
		if new_container is not None and self.__connectedContainer is not new_container:
			self.connectRealtime(new_container)

	@StateProperty(default=False)
	def forecast(self) -> bool:
		return getattr(self, '_forecast', False)

	@forecast.setter
	def forecast(self, value: bool):
		self._forecast = value
		if self.container is not None:
			self.container = LevityDashboard.get_container(self.key)

	@property
	def currentSource(self) -> Plugin | None:
		if self.__connectedContainer is not None:
			return self.__connectedContainer.source

	@StateProperty(allowNone=False, sortOrder=1, default=Stateful, link=Display, dependencies={'keyAndSource', 'connection', 'forecast'})
	def display(self) -> Display:
		return self._display

	@display.setter
	def display(self, value):
		self._display = value

	@display.decode
	def display(self, value) -> Display:
		# TODO: This should not create a new display
		if isinstance(value, dict):
			display_type = value.pop('displayType', DisplayType.Text)
			match display_type:
				case DisplayType.Text:
					return DisplayLabel(parent=self, **value)
				case DisplayType.Gauge:
					from LevityDash.lib.ui.frontends.PySide.Modules.Displays.Gauge import Gauge
					return Gauge(parent=self, **value)
				case DisplayType.Bar:
					from LevityDash.lib.ui.frontends.PySide.Modules.Displays.meter.bar import Bar
					return Bar(parent=self, **value)
				case _:
					raise ValueError(f'Unknown Display Type: {display_type}')

	@StateProperty(key='alignment', sortOrder=5, default=None, allowNone=True, dependencies={'display'})
	def alignment(self) -> Alignment:
		# Write-only shorthand for `display: {valueLabel: {alignment: ...}}`, where the value label keeps and saves its
		# alignment. Nothing read an item-level `alignment`, so `alignment: Left` on a text display did nothing. Gauges and bars ignore it.
		display = getattr(self, 'display', None)
		return display.valueTextBox.alignment if isinstance(display, DisplayLabel) else None

	@alignment.condition(method='get')
	def alignment(self, value) -> bool:
		return False  # the value label saves its own alignment; writing it here as well would say it twice

	@alignment.setter
	def alignment(self, value: Alignment):
		if value is not None and isinstance(self.display, DisplayLabel):
			self.display.valueTextBox.setAlignment(value)

	@alignment.decode
	def alignment(self, value) -> Alignment:
		return None if value is None else Alignment(value)

	@StateProperty(key='title', sortOrder=3, allowNone=False, default=Stateful, dependencies={'display', 'keyAndSource', 'connection', 'forecast'})
	def splitter(self) -> TitleValueSplitter:
		return self._splitter

	@splitter.setter
	def splitter(self, value: TitleValueSplitter):
		self._splitter = value
		value.hide()

	@splitter.decode
	def splitter(self, value: dict | bool | float | str) -> dict:
		match value:
			case bool(value):
				value = {'visible': value}
			case float(value):
				value = {'ratio': value}
			case str(value):
				value = {'text': value}
			case _:
				pass
		return value

	@splitter.factory
	def splitter(self) -> TitleValueSplitter:
		return TitleValueSplitter(surface=self, title=self.title_label, value=self.display)

	@cached_property
	def __requestAttempts(self) -> int:
		return 0

	@property
	def container(self) -> 'MultiSourceContainer':
		return self._container

	@container.setter
	def container(self, container: 'MultiSourceContainer'):
		# Always accept the container unless it is the same as the current one or is None.
		# The rest of the long will be handled by the subscriber and unless the key changes,
		# the container will not be changed.
		if self._container == container or container is None:
			return

		realtimePossible = any(
			not metadata.get('timeseriesOnly', False)
				for plugin in LevityDashboard.plugins.enabled_plugins
				if (metadata := plugin.schema.getExact(self.key, silent=True)) is not None
				   and any(isinstance(obs, RealtimeSource) for obs in plugin.observations)
		)
		self._container = container
		trueRealtimePreferred = False  # This is a placeholder for a future option.

		def setupScheduledCheck():
			raise NotImplementedError

		def startConnecting():
			if not self.forecast:
				firstAttemptContainer: Container = self.container.getRealtimeContainer(self.source, realtimePossible)
			else:
				firstAttemptContainer: Container = self.container.getDaily(self.source)

			if firstAttemptContainer is None:
				# If no realtime provided the MultiSourceContainer to notify when new realtime
				# sources are available.  For now accept anything that is available.
				# It can be assumed from here forward that the MultiSourceContainer will
				# have a realtime source available.
				if not self.forecast:
					container.getPreferredSourceContainer(self, AnySource, firstRealtimeContainerAvailable)
				else:
					container.getDailyContainer(self, AnySource, firstRealtimeContainerAvailable)
			else:
				firstRealtimeContainerAvailable()

		def firstRealtimeContainerAvailable():
			# This should only be called once!
			if not self.forecast:
				anyRealtimeContainer = self.container.getRealtimeContainer(self.source, realtimePossible) or self.container.getRealtimeContainer(self.source, False)
			else:
				anyRealtimeContainer = self.container.getDaily(self.source)

			# Not picky about the source, so just try to connect to anything
			self.connectRealtime(anyRealtimeContainer)

			if self.source is not AnySource and anyRealtimeContainer.source is self.source:
				# Correct source found on first attempt, and it's already connected!
				if not anyRealtimeContainer.isRealtime and not anyRealtimeContainer.isRealtimeApproximate:
					# The source is correct, but it isn't true real value has not been added yet.
					# have the container notify when it is.  This is currently not exactly necessary, since
					# the container is already listening for any changes to the container.  However, it's
					# eventually a 'connect to any true realtime source' will be implemented, and it will be
					# necessary then.

					if not self.forecast:
						def requirementCheck(sources: Iterable['Observation']):
							return any(isinstance(obs, RealtimeSource) for obs in sources)
					else:
						def requirementCheck(sources: Iterable['Observation']):
							return any(isinstance(obs, TimeseriesSource) and obs.period >= timedelta(days=0.8) for obs in sources)

					connect = partial(self.connectRealtime, anyRealtimeContainer)
					anyRealtimeContainer.notifyOnRequirementsMet(self, requirementCheck, connect)

			elif (self.source is AnySource
			      and not self.forecast
			      and realtimePossible
			      and anyRealtimeContainer.isRealtimeApproximate):
				# A true real time source is possible and better than what is
				# currently connected.
				container.getTrueRealtimeContainer(self, AnySource, approximateRealtimeOnLastAttempt)

			elif self.forecast and self.source != anyRealtimeContainer.source:
				# There's a preferred source, but this ain't it...ask the MultiSourceContainer
				# to notify when the preferred source is available.
				container.getPreferredSourceContainer(self, self.source, notPreferredSourceOnLastAttempt)

		# This should be called when a source is specified or changed
		def notPreferredSourceOnLastAttempt():
			if not self.forecast:
				preferredSourceContainer = self.container.getRealtimeContainer(self.source)
			else:
				preferredSourceContainer = self.container.getDaily(self.source)

			# This should never happen
			if preferredSourceContainer is None:
				raise Exception(f'{self.source} is not a valid source or the plugin is not Loaded')

			# This should also never happen
			if preferredSourceContainer.source is not self.source:
				container.getPreferredSourceContainer(self, self.source, notPreferredSourceOnLastAttempt)
				return

			# If the preferred source does not have a realtime value
			if not self.forecast and not preferredSourceContainer.isRealtime:
				# However, the source plugin's schema says it never will
				if preferredSourceContainer.isRealtimeApproximate:
					self.connectRealtime(preferredSourceContainer)
					return

				# For now, it's better than the current connection
				if not self.__connectedContainer.isRealtime:
					self.connectRealtime(preferredSourceContainer)

				def requirementCheck(sources: Iterable['Observation']):
					return any(isinstance(obs, RealtimeSource) for obs in sources)

				# We have the correct source, but a realtime value has not been received yet
				preferredSourceContainer.notifyOnRequirementsMet(self, requirementCheck, wasPreferredSourceButNotTrueRealtime)

		# This should be called when any source will be accepted
		def approximateRealtimeOnLastAttempt():
			# ask for containers again, but only those with true realtime sources
			trueRealtimeContainer = self.container.getRealtimeContainer(AnySource, strict=True)

			# Still no true realtime sources check if any of the loaded plugins
			# have a realtime source according to their respective schemas
			# This should never happen though.
			if trueRealtimeContainer is None:
				raise Exception(f'No true realtime source found for {self.source}')

			# # "I'll fuckin' do it again! guh-HYuK"
			# if realtimePossible:
			# 	if self.__requestAttempts < 10:
			# 		self.__requestAttempts += 1
			# 		container.getPreferredSourceContainer(self.source, firstRealtimeContainerAvailable())
			# 	else:
			# 		# TODO: Implement a time scheduled check and disconnect from MultiSourceContainer
			# 		pass
			#
			# # Accept a realtime approximate source and connect to it if not already
			# self.connectToAny()

			# If the preferred source does not have a realtime value
			if trueRealtimeContainer.isRealtimeApproximate:
				# However, the source plugin's schema says it never will
				if trueRealtimeContainer.isTimeseriesOnly:
					self.connectRealtime(trueRealtimeContainer)

				# For now, it's better than the current connection
				if not self.__connectedContainer.isRealtime:
					self.connectRealtime(trueRealtimeContainer)

				def requirementCheck(sources: Iterable['Observation']):
					return any(isinstance(obs, RealtimeSource) for obs in sources)

				# We have the correct source, but a realtime value has not been received yet
				trueRealtimeContainer.notifyOnRequirementsMet(self, requirementCheck, approximateRealtimeOnLastAttempt)
				return

			# Everything checks out, connect to the realtime source
			self.connectRealtime(trueRealtimeContainer)

		def wasPreferredSourceButNotTrueRealtime():
			preferredTrueRealtimeContainer = self.container.getRealtimeContainer(self.source, strict=True)
			self.connectRealtime(preferredTrueRealtimeContainer)

		if self._action_pool.can_execute:
			startConnecting()
		else:
			self._action_pool.add(startConnecting)
		if self.source is AnySource:
			container.onRankChange(self.reconsiderSource)

	def reconsiderSource(self, reason=None) -> None:
		"""A panel that takes any source uses whichever answered first, then moves to the ranked one once that has a value
		(not the other way round: a source that has gone quiet is passed over by the ranking itself)."""
		try:
			connected = self.__connectedContainer
			if self.source is not AnySource or connected is None or self._container is None:
				return
			best = self._container.getDaily(AnySource) if self.forecast else self._container.getRealtimeContainer(AnySource)
			if reason:
				log.warning(f'Realtime {self.key.name} re-check after {reason}: connected to {connected!r}, ranked is {best!r}{" (same)" if best is connected else ""}')
			if best is None or best is connected:
				return
			if not self.forecast and not (best.isRealtime or best.isRealtimeApproximate):
				return
			log.warning(f'Realtime {self.key.name}: moving from {connected!r} to the ranked source {best!r}')
			self.connectRealtime(best)
		except Exception:
			log.warning(f'Realtime {self.key.name}: could not move to the ranked source', exc_info=True)

	# @thread_safe
	def connectRealtime(self, container: Container):
		if self.__connectedContainer is container:
			return True
		try:
			disconnected = self.disconnectRealtime()
		except ValueError:
			disconnected = True
		if not disconnected:
			raise ValueError('Failed to disconnect from existing timeseries')

		if connected := container.channel.connectSlot(self.updateSlot):
			self.__connectedContainer = container
			self.__connectedKey = self._key
			log.verbose(f'Realtime {self.key.name} connected to {self.__connectedContainer.log_repr}', verbosity=1)
		else:
			log.warning(f'Realtime {self.key.name} failed to connect to {container.log_repr}')
			return

		if self.display.displayType == DisplayType.Text:
			if container.metadata['type'] == 'icon' and container.metadata['iconType'] == 'glyph':
				self.display.valueTextBox.textBox.setTextAccessor(None)
			if self.title_label.isEnabled() and self.title_label.allowDynamicUpdate():
				self.title_label.textBox.setTextAccessor(lambda: container.title)
			self.display.refresh()

		if self.display.displayType == DisplayType.Gauge:
			self.display: 'Gauge'
			self.display.valueClass = container.value_type
			value = container.now.value
			self.display.value = value

		self.lastUpdate = process_time()
		self._refreshEstimator.observe(monotonic())
		self.__updateTimeOffsetLabel()
		self.updateToolTip()

		return connected

	def disconnectRealtime(self) -> bool:
		if self.__connectedContainer is not None:
			disconnected = self.__connectedContainer.source.publisher.disconnectChannel(getattr(self, '_Realtime__connectedKey', None) or self._key, self.updateSlot)
			if disconnected:
				log.debug(f'Realtime {self.key.name} disconnected from {self.__connectedContainer}')
				self.__connectedContainer = None
			else:
				log.warning(f'Realtime {self.key.name} failed to disconnect from {self.__connectedContainer}')
			return disconnected
		raise ValueError('No timeseries connected')

	@Slot(MultiSourceContainer)
	def testSlot(self, container: MultiSourceContainer):
		if isinstance(container, MultiSourceContainer):
			self.container = container
			LevityDashboard.get_channel(self.key).disconnectSlot(self.testSlot)

	def adjustContentStaleTimer(self):

		self.__updateTimeOffsetLabel()
		last = self.lastUpdate or process_time()
		self.updateFreqency = process_time() - last

		def resumeRegularInterval():
			self.contentStaleTimer.stop()
			falloff = self.updateFreqency*0.1
			self.contentStaleTimer.setInterval(1000*falloff)
			self.contentStaleTimer.timeout.disconnect(resumeRegularInterval)
			self.contentStaleTimer.start()

		self.contentStaleTimer.setInterval(1000*(self.updateFreqency + 15))
		self.contentStaleTimer.start()

	@Slot(object)
	def updateSlot(self, *args):
		self.setOpacity(1)
		if hasattr(self.display, 'setStale'):
			self.display.setStale(False)
		self._refreshEstimator.observe(monotonic())
		self.__updateTimeOffsetLabel()
		if self.display.displayType is DisplayType.Text:
			self.display.refresh()
		elif self.display.displayType is DisplayType.Gauge:
			value = self.container.value.now.value
			self.display.value = value
		self.updateToolTip()
		# loop.call_soon_threadsafe(self.adjustContentStaleTimer)

	def updateToolTip(self):
		try:
			container = self.__connectedContainer
			name = self.currentSource.name
			if not container.isRealtime:
				if (s := getattr(self.value, 'source', None)) is not None and (n := getattr(s, 'name', None)) is not None:
					name += f': {n}'
			if container.isDailyOnly:
				self.setToolTip(f'{name} {self.value.timestamp:%-m/%-d}\nUpdated: {now():%-I:%M%p}')
			else:
				self.setToolTip(f'{name} @ {container.now.timestamp:%-I:%M%p}')

		except AttributeError:
			self.setToolTip('')

	def __updateTimeOffsetLabel(self):
		value = self.value
		if not SHOW_TIME_OFFSET or self.__connectedContainer.isDailyOnly:
			self.timeOffsetLabel.setEnabled(False)
		elif value is not None and value.isValid and abs(Now() - value.timestamp) > self._refreshEstimator.staleAfter(
			# A realtime source states no period; the estimator learns it from the updates it delivers.
			None if isinstance(value.source, RealtimeSource) else value.source.period
		):
			self.timeOffsetLabel.setEnabled(True)
		else:
			self.timeOffsetLabel.setEnabled(False)

	def contentStaled(self):
		self.timeOffsetLabel.setEnabled(SHOW_TIME_OFFSET)
		self.setOpacity(sorted((self.opacity() - 0.1, 0.6, 1))[0])
		if hasattr(self.display, 'setStale'):
			self.display.setStale(True)
		self.update()

	@property
	def value(self) -> ObservationValue | None:
		if self.__connectedContainer is None:
			return None
		try:
			return self.__connectedContainer.value
		except AttributeError:
			return None

	def mouseDoubleClickEvent(self, event: QGraphicsSceneMouseEvent):
		if self.splitter.isUnderMouse():
			event.ignore()
			return
		super(Realtime, self).mouseDoubleClickEvent(event)

	def mousePressEvent(self, mouseEvent: QGraphicsSceneMouseEvent):
		if item := self.focusProxy():
			if not item.isUnderMouse():
				if isinstance(item, ResizeHandle):
					item.parent.hide()
				else:
					item.hide()
				self.setFocusProxy(None)
				self.setFocus(Qt.MouseFocusReason)
		if self.display.displayType is DisplayType.Text:
			if self.display.displayProperties.unitPosition == 'floating' and self.display.unitTextBox.isAncestorOf(self.scene().itemAt(mouseEvent.scenePos(), QTransform())):
				self.display.unitTextBox.setFocus(Qt.MouseFocusReason)
				self.display.unitTextBox.mousePressEvent(mouseEvent)
				self.setFocusProxy(self.display.unitTextBox)
				return
		super().mousePressEvent(mouseEvent)

	def mouseMoveEvent(self, event: QGraphicsSceneMouseEvent):
		if self.focusProxy():
			self.focusProxy().mouseMoveEvent(event)
			return
		super(Realtime, self).mouseMoveEvent(event)

	def focusInEvent(self, event: QFocusEvent):
		if self.display.displayType is DisplayType.Text:
			if self.display.splitter.isEnabled():
				self.display.splitter.show()
			if self.display.displayProperties.unitPosition == 'floating':
				self.display.unitTextBox.resizeHandles.show()
		super(Realtime, self).focusInEvent(event)

	def focusOutEvent(self, event: QFocusEvent):
		if self.display.displayType is DisplayType.Text:
			self.display.splitter.hide()
			# self.display.valueTextBox.marginHandles.hide()
			# self.display.unitTextBox.marginHandles.hide()
		super(Realtime, self).focusOutEvent(event)

	def changeSource(self, newSource: Plugin):
		self.source = newSource

	@property
	def name(self):
		return f'{str(self._key.name)@TitleCamelCase}-0x{self.uuidShort.upper()}'

	@classmethod
	def validate(cls, item: dict, context=None):
		panelValidation = super(Realtime, cls).validate(item, context)
		key = connectionKey(item)
		if key:
			return panelValidation and key
		display = item.get('display')
		if isinstance(display, dict) and display.get('shares'):
			return panelValidation   # shares draws its own keys; no single key is needed
		return panelValidation and key

	# def hoverEnterEvent(self, event: QGraphicsSceneHoverEvent):
	# 	self.setScale(1.1)
	# 	self.setTransformOriginPoint(self.boundingRect().center())
	# 	super(Realtime, self).hoverEnterEvent(event)
	#
	# def hoverLeaveEvent(self, event: QGraphicsSceneHoverEvent):
	# 	self.setScale(1)
	# 	super(Realtime, self).hoverLeaveEvent(event)
	#
	# def hoverMoveEvent(self, event: QGraphicsSceneHoverEvent):
	# 	# tilt the item towards the mouse with QTransform sheering
	# 	transform = QTransform()
	# 	tPoint = event.pos()# - self.boundingRect().center()
	# 	x = event.pos().x() / self.width() - 0.5
	# 	y = event.pos().y() / self.height() - 0.5
	# 	x *= -0.001
	# 	y *= 0.001
	# 	y = 0
	# 	# if x > 0:
	# 	# 	tPoint.setX(self.width())
	# 	# else:
	# 	# 	tPoint.setX(0)
	# 	self.setTransformOriginPoint(tPoint)
	# 	print(f'\r{x:0.4f}, {y:0.4f}', end='')
	# 	# transform.setMatrix(1, 0, x, 0, 1, y, 0, 0, 1)
	# 	# self.setTransform(transform)

	def __del__(self):
		self._container.source.publisher.disconnectChannel(self.key, self.updateSlot)
		log.debug(f'{self.name} deleted')
		super(Realtime, self).__del__()


from LevityDash.lib.plugins.periods import resolvePeriod


def _isExpression(text: str) -> bool:
	try:
		return Expression.parse(text).plainKey is None
	except Exception:
		return False


def flattenConnection(item: dict) -> dict:
	"""Move a `connection:` into the item's own `key:` / `source:`, in place.

	`connection: X` is `connection: {key: X}`. A `key:` or `source:` written on
	the item beats the one inside `connection:`. Code that reads a raw item
	(the loader, a stack matching its children) calls this first, so it only
	ever has to know the flat form.
	"""
	if 'connection' not in item:
		return item
	connection = item.pop('connection')
	if not isinstance(connection, dict):
		connection = {'key': connection}
	for name, value in connection.items():
		item.setdefault(name, value)
	return item


def connectionKey(item: dict):
	"""The key text of a raw item, from `key:` or `connection:`; None without one."""
	if 'key' in item:
		return item['key']
	connection = item.get('connection')
	return connection.get('key') if isinstance(connection, dict) else connection


def placeConnection(item: dict, plugins) -> tuple | None:
	"""Resolve `where:` on a flat raw item to the one device there, in place.

	The item's `key` becomes the key scoped to that device (`…#bedroom`) and
	`where` leaves the item. Returns `(where, key as written)` for
	`Realtime.rememberPlace` to put back on the panel, so a save writes what the
	file said. Returns None when the item has no `where`. A `where` that cannot
	name exactly one device, or sits on an expression or a key that already
	names a device, is logged and the key stays as written.

	It runs before the panel exists because a panel connects to its container
	once, when its key is first set.
	"""
	if 'where' not in item:
		return None
	try:
		where = normalizePlace(item.pop('where'))
	except ValueError as e:
		log.warning(f'Realtime panel where: {e}; ignoring it')
		return None
	if where is None:
		return None
	written = item.get('key')
	if not isinstance(written, str) or _isExpression(written):
		log.warning(f'Realtime panel {written!r}: where applies to a plain key, not an expression; ignoring where: {where}')
		return where, written
	key = CategoryItem(written)
	if key.identity:
		log.warning(f'Realtime panel {key}: the key already names a device with #{key.identity}; ignoring where: {where}')
		return where, written
	found = identitiesAt(where, plugins)
	if len(found) == 1:
		item['key'] = str(key.withIdentity(found[0]))
	elif found:
		log.warning(f'Realtime panel {key}: where: {where} matches {len(found)} devices ({", ".join(found)}); a panel needs one, so name a single place')
	else:
		log.warning(f'Realtime panel {key}: where: {where} matches no device; check the place in the plugin config')
	return where, written


def placePeriod(item: dict, plugins, written=None) -> tuple | None:
	"""Turn `period:` (and `using:`) on a flat raw item into the key it stands for, in place.

	The item's `key` becomes the key a plugin reports that window under, or the
	matching expression (see `lib/plugins/periods.py`); `period` and `using`
	leave the item. Returns `(period, using, key as written)` for
	`Realtime.rememberPeriod`, or None when the item has no `period`. A period
	that cannot be read is logged and the key stays as written. `written` is the
	key before `placeConnection` scoped it, when it did.
	"""
	if 'period' not in item:
		item.pop('using', None)
		return None
	period, using = item.pop('period'), item.pop('using', None)
	text = item.get('key')
	if written is None:
		written = text
	if period is None:
		return None
	if not isinstance(text, str) or _isExpression(text):
		log.warning(f'Realtime panel {text!r}: period applies to a plain key, not an expression; ignoring period: {period}')
		return str(period), using, written
	try:
		item['key'] = resolvePeriod(text, period, using, lambda k: any(k in getattr(p, 'schema', ()) for p in plugins))
	except ValueError as e:
		log.warning(f'Realtime panel {text}: {e}; ignoring period')
	return str(period), using, written


class RealtimeText(Realtime, tag='realtime.text'):

	@property
	def subtag(self) -> str:
		return 'text'

	@StateProperty(key='display')
	def display(self) -> 'DisplayLabel':
		pass

	@display.decode
	def display(self, value) -> Display:
		# TODO: This should not create a new display, move creation to factory
		if isinstance(value, dict):
			value.pop('displayType', DisplayType.Text)
			return DisplayLabel(parent=self, **value)


class RealtimeGauge(Realtime, tag='realtime.gauge'):

	@property
	def subtag(self) -> str:
		return 'gauge'

	@StateProperty(key='display')
	def display(self) -> Display:
		pass

	@display.decode
	def display(self, value) -> Display:
		# TODO: This should not create a new display
		if isinstance(value, dict):
				value.pop('displayType', DisplayType.Gauge)
				from LevityDash.lib.ui.frontends.PySide.Modules import Gauge
				return Gauge(parent=self, **value)


class RealtimeBar(Realtime, tag='realtime.bar'):

	@property
	def subtag(self) -> str:
		return 'bar'

	@StateProperty(key='display')
	def display(self) -> Display:
		pass

	@display.decode
	def display(self, value) -> Display:
		if isinstance(value, dict):
			# A bar reports `DisplayType.Gauge` (it is a `Meter`), which is what this class's
			# value feed keys on, so the same updateSlot path drives both.
			value.pop('displayType', DisplayType.Gauge)
			from LevityDash.lib.ui.frontends.PySide.Modules.Displays.meter.bar import Bar
			return Bar(parent=self, **value)


# Parked (2026-10-04): the "21 minutes ago" label cluttered every stale panel.
# The label and its logic stay; flip this to bring it back.
SHOW_TIME_OFFSET = False


class TimeOffsetLabel(Label):

	def __init__(self, parent, *args, **kwargs):
		kwargs['geometry'] = {'x': 0.7, 'y': 0.85, 'width': 0.3, 'height': 0.15, 'relative': True}
		super(TimeOffsetLabel, self).__init__(parent, alignment=AlignmentFlag.BottomRight, *args, **kwargs)
		# Refreshes its own "x ago" text once a minute on a LOCAL timer -
		# deliberately not the app-global ClockSignals: a panel's stale label
		# is a purely local concern (time never crosses the wire), and the
		# global clock isn't guaranteed to exist when a stale value enables
		# the label during startup (crashed mode=remote dashboard loads).
		# (unparented: this is a QGraphicsItem, not a QObject, so the timer
		# can't be parented to it - the Python reference keeps it alive)
		self._refreshTimer = QTimer(interval=60_000)
		self._refreshTimer.timeout.connect(self.refresh)

	def refresh(self):
		if not self.isEnabled():
			return
		offset = Now() - self.parent.value.timestamp
		value = Second(offset.total_seconds()).auto
		value.precision = 0
		if value > 0:
			self.text = f'{value:unit=False} {type(value).pluralUnit} ago'
		else:
			self.text = f'in {value: format:{"{value}"}, type: g} {type(value).pluralUnit}'

	def setEnabled(self, enabled: bool) -> None:
		super(TimeOffsetLabel, self).setEnabled(enabled)
		if enabled:
			self.show()
			self._refreshTimer.start()
			self.refresh()
		else:
			self.hide()
			self._refreshTimer.stop()


class LockedRealtime(Realtime):
	savable = False
	deletable = False

	__defaults__ = {
		'geometry':  {'x': 0, 'y': 0, 'width': '100px', 'height': '100px'},
		'movable':   False,
		'resizable': False,
		'locked':    True,
	}

	# Section LockedRealtime
	def __init__(self, *args, **kwargs):
		kwargs['showTitle'] = True
		kwargs['margins'] = {'left': 0, 'right': 0, 'top': 0, 'bottom': 0}
		super(LockedRealtime, self).__init__(*args, **kwargs)
		self.clickHoldTimer = mouseHoldTimer(self.startPickup, interval=1000)
		self.freeze()
		self.locked = True
		self.setZValue(self.parent.zValue() + 100)

	def mousePressEvent(self, mouseEvent: QGraphicsSceneMouseEvent):
		self.clickHoldTimer.start(mouseEvent.scenePos())
		mouseEvent.accept()

	def mouseMoveEvent(self, event: QGraphicsSceneMouseEvent):
		self.clickHoldTimer.updatePosition(event.scenePos())
		event.accept()

	def mouseReleaseEvent(self, mouseEvent: QGraphicsSceneMouseEvent):
		self.clickHoldTimer.stop()
		mouseEvent.accept()

	def startPickup(self):
		item = self
		state = {'key': str(item.key)}
		info = QMimeData()
		info.state = state
		info.setText(str(item.key))
		info.setData('text/plain', QByteArray(str(item.key).encode('utf-8')))
		drag = QDrag(self.scene().views()[0])
		drag.setPixmap(item.pix)
		drag.setHotSpot(item.rect().center().toPoint())
		# drag.setParent(child)
		drag.setMimeData(info)
		self.parent.collapse()
		self.parent.startHideTimer(.5)
		drag.start()

	@property
	def pix(self) -> QPixmap:
		rect = self.rect()
		rect = self.globalTransform.mapRect(rect)
		pix = QPixmap(rect.size().toSize())
		pix.fill(Qt.transparent)
		painter = QPainter(pix)
		painter.translate(rect.center().toPoint())
		# painter.setTransform(self.transform())
		# painter.setWorldTransform(self.globalTransform)
		painter.setRenderHint(QPainter.Antialiasing)
		opt = QStyleOptionGraphicsItem(15)
		opt.rect.setRect(*rect.toRect().getCoords())
		opt.exposedRect.setRect(*rect.toRect().getCoords())
		# opt.exposedRect = self.containingRect
		# opt.rect = self.containingRect
		self.paint(painter, opt, None)
		textBox = self.display.valueTextBox.textBox
		textRect = textBox.boundingRect()
		scale = min(rect.width()/textRect.width(), rect.height()/textRect.height())
		painter.scale(scale, scale)
		textBox.paint(painter, opt, None)
		return pix


class MeasurementDisplayProperties(Stateful):
	__measurementHash: int = 0
	__valueUnitRatio: Size.Height = Size.Height(0.2, relative=True)
	_floatingOffset = Size.Height(5, absolute=True)

	"""
	Properties for how a label should display its value.  It is assumed that the value is a WeatherUnit Measurement.
	Attributes that are unset will provide the default value for the Measurement as specified WeatherUnit config.

	Example Config
	--------------
	root:
		maxLength: 2
		precision: 1
		unit: 'F'
		format: '{value}{decorator}'
		unitPosition: 'inline'
		shorten: False
		convertTo: 'Fahrenheit'
		unitSize: 20%
	"""

	label: 'DisplayLabel'
	maxLength: int
	precision: int
	unitPosition: DisplayPosition
	unit_string: str | None
	shorten: bool

	# Section MeasurementDisplayProperties
	"""
	Parameters
	----------
	maxLength : int, optional
		The maximum length of the label.  If the value is longer than this, it will be truncated.
	precision : int, optional
		The number of decimal places to display.  If the value is a float, it will be rounded to this number of decimal places.
	unitDisplayPosition : UnitDisplayPosition, default='Auto'
		How the unit should be displayed.
	shorten : bool, optional
		If True, if the value is longer than the allowed length and there are no decimal places to round, the value will be
		displayed in the next order of magnitude.
			Example: '1024m' becomes '1.0km'
	"""

	def _afterSetState(self):

		self.updateSplitter()

	@defer
	def updateSplitter(self):
		try:
			self.splitter.updateUnitDisplay()
		except AttributeError as e:
			log.debug(f'Failed to update splitter: {e}')

	def updateLabels(self):
		if self.__isValid:
			self.valueTextBox.textBox.refresh()
			if self.hasUnit:
				self.unitTextBox.textBox.refresh()

	@property
	def __isValid(self) -> bool:
		return self.localGroup.value is not None

	@StateProperty(key='unit-string', default=Unset, allowNone=False)
	def unit_string(self) -> str:
		if self.__unit is Unset:
			measurement = self.measurement
			# Respect the measurement's own showUnit default (e.g. Temperature
			# is False since its decorator - deg symbol - already conveys a
			# unit): without this, hasUnit ends up True for any measurement
			# with a non-empty .unit regardless of showUnit, since
			# .unit is a raw attribute unaffected by the flag that's
			# specifically meant to answer this "should the unit typically be
			# shown" question. Only applies to this unconfigured default -
			# an explicit unit-string in a dashboard's YAML still wins.
			if not getattr(measurement, 'show_unit', True):
				return ''
			return getattr(measurement, 'unit', '')
		return self.__unit

	@unit_string.setter
	def unit_string(self, value):
		self.__unit = value

	@unit_string.condition
	def unit_string(self, value):
		return value != getattr(self.measurement, 'unit', value)

	@property
	def hasUnit(self) -> bool:
		return self.unit_string is not Unset and self.unit_string

	@StateProperty(key='max-length', default=Unset, allowNone=False)
	def maxLength(self) -> int:
		if self.__maxLength is Unset and self.__isValid:
			return getattr(self.measurement, 'digit_budget', Unset)
		return self.__maxLength

	@maxLength.condition
	def maxLength(self) -> bool:
		return self.__maxLength is not Unset

	@maxLength.setter
	def maxLength(self, value: int):
		self.__maxLength = value

	@StateProperty(default=Unset, allowNone=False)
	def precision(self) -> int:
		if self.__precision is Unset and self.__isValid:
			return getattr(self.measurement, 'precision', Unset)
		return self.__precision

	@precision.setter
	def precision(self, value: int):
		self.__precision = value

	@precision.condition(method={'get'})
	def precision(self) -> bool:
		return self.__precision is not Unset

	@StateProperty(default=LocationFlag.Horizontal, allowNone=False)
	def splitDirection(self) -> LocationFlag:
		return self.__splitDirection

	@splitDirection.setter
	def splitDirection(self, value: LocationFlag):
		self.__splitDirection = value

	@splitDirection.decode
	def splitDirection(self, value: str) -> LocationFlag:
		return LocationFlag[value]

	@cached_property
	def titleSplitter(self) -> TitleValueSplitter | None:
		return self.localGroup.splitter

	@property
	def titleSplitDirection(self) -> LocationFlag:
		if (titleSplitter := getattr(self, 'titleSplitter', None)) is not None:
			return titleSplitter.location
		return LocationFlag.Horizontal

	@property
	def unitPosition(self) -> DisplayPosition:
		if self.__isValid and self.hasUnit:
			if self._unitPosition == DisplayPosition.Auto:
				if getattr(self.measurement, 'show_unit', False):
					if self.titleSplitDirection == LocationFlag.Horizontal:
						unitText = f'{self.measurement:format: {"{unit}"}}'
						if len(unitText) > 2:
							return DisplayPosition.Auto
						elif len(unitText) == 0:
							return DisplayPosition.Hidden
						return DisplayPosition.Inline
					else:
						return DisplayPosition.Inline
				return DisplayPosition.Hidden
			return self._unitPosition
		return DisplayPosition.Hidden

	@unitPosition.setter
	def unitPosition(self, value: DisplayPosition):
		self._unitPosition = value

	@StateProperty(key='unitPosition', default=DisplayPosition.Auto, allowNone=False, after=updateSplitter)
	def _unitPosition(self) -> DisplayPosition:
		return self.__unitPosition

	@_unitPosition.setter
	def _unitPosition(self, value: DisplayPosition):
		self.__unitPosition = value

	@_unitPosition.decode
	def _unitPosition(self, value: str) -> DisplayPosition:
		return DisplayPosition[value]

	@StateProperty(default=Unset, allowNone=False)
	def shorten(self) -> bool:
		if self.__shorten is Unset and self.__isValid:
			return getattr(self.measurement, 'shorten', Unset)
		return self.__shorten

	@shorten.setter
	def shorten(self, value: bool):
		self.__shorten = value

	@shorten.condition
	def shorten(self) -> bool:
		return self.__shorten is not Unset

	@StateProperty(key='unitSize', default=__valueUnitRatio, allowNone=True)
	def _unitSize(self) -> Size.Height:
		return self.__valueUnitRatio

	@_unitSize.setter
	def _unitSize(self, value: Size.Height):
		assert isinstance(value, Size.Height)
		self.__valueUnitRatio = value

	@_unitSize.decode
	def _unitSize(self, value: str | int | float | Length) -> Size.Height:
		value = parseSize(value, Size.Height(0.2, relative=True))
		if isinstance(value, Length):
			value = Size.Height(value)
		return value

	@_unitSize.encode
	def _unitSize(self, value: Size.Height) -> str:
		return str(value)

	@_unitSize.condition
	def _unitSize(self):
		return self.unitPosition != DisplayPosition.Hidden \
		       and self.unitPosition != DisplayPosition.Floating \
		       and self.unitSize is not None

	@property
	def valueUnitRatio(self) -> Size.Height:
		if self.__isValid:
			value = self.__valueUnitRatio
			if not isinstance(value, RelativeFloat) and isinstance(value, Dimension):
				value = value.toRelative(self.geometry.absoluteHeight)
			elif not isinstance(value, Dimension):
				value = Size.Height(float(value), relative=True)
			return value
		return Size.Height(0.0, relative=True)

	@valueUnitRatio.setter
	def valueUnitRatio(self, value: Size.Height):
		existing = self.__valueUnitRatio
		if isinstance(existing, Dimension):
			if isinstance(existing, RelativeFloat):
				pass
			elif existing.isPhysicalMeasurement and isinstance(value, RelativeFloat):
				value = Length.Inch(value.toAbsoluteF(self.geometry) / getDPI())
				value = type(existing)(value)
			elif existing.absolute and isinstance(value, RelativeFloat):
				value = value.toAbsolute(self.geometry)
		elif not isinstance(value, Dimension):
			value = Size.Height(float(value), relative=True)

		self.__valueUnitRatio = value

	#: The size of a baseline unit as a share of the value, when `unitSize` does not set one. design-standards.md asks for 40 to 50 %.
	baselineUnitRatio: float = 0.45

	@staticmethod
	def unitTail(measurement) -> str:
		"""The unit text to draw small after a value, or '' when it belongs at the value's size.

		A degree or percent sign is a mark on the number, not a word beside it, so it stays in the value's own run.
		"""
		if not isinstance(measurement, Measurement):
			return ''
		# What the measurement prints after its number is the unit as the display shows it ('mph', '°', '%').
		whole, bare = str(measurement).strip(), str(measurement.withoutUnit).strip()
		unit = whole[len(bare):].strip() if bare and whole.startswith(bare) else ''
		return unit if any(c.isalpha() for c in unit) else ''

	@property
	def default_unit_ratio(self) -> float:
		"""Relative unit height used when no explicit unitSize is configured."""
		default = MeasurementDisplayProperties._unitSize.default(type(self))
		try:
			return float(default)
		except (TypeError, ValueError):
			return 0.2

	@property
	def unitSize(self) -> Size.Height | None:
		value = self.__valueUnitRatio
		if value is MeasurementDisplayProperties._unitSize.default(type(self)):
			return None
		return value

	@property
	def unitSize_px(self) -> float | None:
		if u := self.unitSize:
			return u.toAbsoluteF(self.geometry.absoluteHeight)

	@property
	def relativeUnitSize(self) -> Size.Height | None:
		value = self.__valueUnitRatio
		if value is MeasurementDisplayProperties.valueUnitRatio.default(type(self)):
			return None
		if not isinstance(value, RelativeFloat):
			value = value.toRelative(self.geometry.absoluteHeight)
		return value

	@StateProperty(key='floating-offset', default=_floatingOffset)
	def floatingOffset(self) -> Size.Height | Length:
		return self._floatingOffset

	@floatingOffset.setter
	def floatingOffset(self, value: Size.Height | Length):
		self._floatingOffset = value
		if isinstance(value, RelativeFloat):
			value.relativeTo = self.parent

	@floatingOffset.decode
	def floatingOffset(self, value: str | int | float | Number) -> Size.Height | Length:
		return parseSize(value, DisplayLabel.floatingOffset.default)

	@property
	def floatingOffset_px(self) -> float:
		return size_px(self.floatingOffset, self.geometry)

	@StateProperty(key='format', default=None, allowNone=True)
	def formatString(self) -> str | None:
		try:
			return self.__format
		except AttributeError:
			return None

	@formatString.setter
	def formatString(self, value: str):
		self.__format = value

	@StateProperty(key='format-hint', default=None, allowNone=True, after=updateLabels)
	def formatHint(self) -> str | None:
		"""`format-hint` as configured. The derived hint is not reported here, so a save does not write it back as if set."""
		return getattr(self.valueTextBox.textBox, '_explicitHint', None)

	@formatHint.setter
	def formatHint(self, value: str):
		self.valueTextBox.textBox._formatHint = value

	_hintCache: tuple | None = None

	def valueHint(self, font: QFont) -> str | None:
		"""The widest text this display can show, with every digit set to the widest glyph the font has.

		The value is sized against this and not against the number on show, so 7, 13 and 101 come out
		at one size. The widest text is the widest of: the formatted ends of the type's limits when
		both are finite (a percentage: 0% to 100%), else the largest number the digit budget allows,
		with a minus sign if the type goes below zero. None when the value is not a number or has no
		digits (a compass point, a time of day); the value is then sized against itself.
		"""
		measurement = self.measurement
		if not isinstance(measurement, Measurement) or isinstance(self.formatString, str) and self.formatString in ('duration', 'escalate', 'escalate-short'):
			return None
		try:
			live = self._textFor(measurement)
			if not live or not any(c.isdigit() for c in live):
				return None
			key = (type(measurement), repr(self.formatString), repr(self.unit_dict), self.precision, self.unitPosition, font.key())
			if (cached := self._hintCache) is not None and cached[0] == key:
				return cached[1]
			low, high = (float(x) for x in measurement._limits)
			if isfinite(low) and isfinite(high):
				values = [low, high]
			else:
				digits = max(1, int(self.maxLength if self.maxLength is not Unset else measurement.digit_budget))
				values = [10 ** n - 1 for n in range(1, digits + 1)]
				if low < 0:
					values += [-(10 ** n - 1) for n in range(1, max(digits - 1, 1) + 1)]
			texts = []
			for value in values:
				probe = type(measurement)(value)
				probe.__dict__.update(measurement.__dict__)
				text = self._textFor(probe)
				if text and any(c.isdigit() for c in text):
					texts.append(text)
			metrics = QFontMetricsF(font)
			digit = max('0123456789', key=metrics.horizontalAdvance)
			texts = [''.join(digit if c.isdigit() else c for c in text) for text in texts]
			hint = max(texts, key=metrics.horizontalAdvance) if texts else None
		except Exception as e:  # noqa: BLE001 - sizing must never abort a load
			guiLog.warning(f'{self.__class__.__name__} could not size its value to its range: {e!r}')
			return None
		self._hintCache = (key, hint)
		return hint

	def format(self, value: Measurement) -> str:
		formatString = self.formatString
		if formatString is not None:
			if isinstance(value, Measurement):
				formatString = f'format:{formatString}'
			return value.__format__(formatString)
		elif value is None:
			return "–"
		return str(value)

	_unitRefreshTimer: QTimer | None = None
	_unitRefreshCancelled: bool = False

	def _scheduleUnitRefresh(self):
		# One owned single-shot timer rather than a free-floating singleShot, so
		# delete() can cancel a refresh that has not fired yet.
		if self._unitRefreshCancelled:
			return
		if (timer := self._unitRefreshTimer) is None:
			timer = self._unitRefreshTimer = QTimer(singleShot=True, interval=0)
			# Owned by the GUI thread even when first scheduled from a data callback.
			timer.moveToThread(QApplication.instance().thread())
			timer.timeout.connect(self.unitTextBox.textBox.refresh)
		startTimerSafe(timer)

	def _cancelUnitRefresh(self):
		self._unitRefreshCancelled = True
		if (timer := self._unitRefreshTimer) is not None:
			stopTimerSafe(timer)

	@property
	def measurement(self) -> Measurement | datetime | None:
		value = self.localGroup.value
		if isinstance(value, _OBSERVATION_VALUE_TYPES):
			value = value.value
		if (convertTo := self.convertTo) is not None and value is not None and value is not NoValue:
			try:
				value = convertTo(value)
			except Exception as e:
				log.warning(f'Could not convert {value} to {convertTo}', exc_info=e)
		if hash((value, type(value))) != self.__measurementHash:
			self.__measurementHash = hash((value, type(value)))
			self._scheduleUnitRefresh()
		if isinstance(value, Measurement) and (unit_dict := self.unit_dict):
			# The observation hands every consumer of a key the same Measurement. Writing this
			# display's unit and precision into it changed what a gauge caption on the same key
			# printed, depending on which of the two reached the value first.
			value = copy.copy(value)
			value.__dict__.update(unit_dict)
		return value

	@property
	def unit_dict(self) -> dict[str, str|int]:
		unit_props = {}
		if self.__shorten is not Unset:
			unit_props['_shorten'] = parse_bool(self.__shorten)
		if self.__unit is not Unset:
			unit_props['_unit'] = self.__unit
		if self.__precision is not Unset:
			unit_props['_precision'] = int(self.__precision)
		if self.__maxLength is not Unset:
			unit_props['_digit_budget'] = int(self.__maxLength)
		return unit_props

	@property
	def icon(self) -> Icon | None:
		value = self.localGroup.value
		if isinstance(value, _OBSERVATION_VALUE_TYPES) and value.isIcon:
			value = value.icon
		else:
			return None
		icon = getIcon(value)
		return icon

	@property
	def text(self) -> str | None:
		return self._textFor(self.measurement)

	def _textFor(self, measurement) -> str | None:
		"""The value text for `measurement`; `text` is this applied to the live value, `valueHint` to probes."""
		if isinstance(measurement, Measurement):
			if (precision := self.precision) is not Unset and measurement.precision != precision:
				measurement.precision = precision
			if (formatString := self.formatString) is not None and measurement is not None:
				if formatString == 'duration':
					return formatDuration(measurement)
				if formatString in ('escalate', 'escalate-short'):
					try:
						seconds = float(Second(measurement))
					except Exception as e:  # noqa: BLE001 - not a time measurement: show it plainly
						log.warning(f'could not write {measurement!r} as a countdown: {e!r}')
						return str(measurement).strip()
					return formatEscalate(seconds, short=formatString == 'escalate-short')
				if isinstance(formatString, dict):
					formatString = f'{", ".join(f"{k}={value}" for k, value in formatString.items())}'
				return f'{measurement:{formatString}}'
			elif measurement is None:
				return None
			elif self.unitPosition == DisplayPosition.Baseline and not self.unitTail(measurement):
				return str(measurement).strip()  # a unit that is only a mark (°, %) stays in the value's run
			elif self.unitPosition != DisplayPosition.Inline:
				return measurement.withoutUnit
			return str(measurement).strip()
		elif isinstance(measurement, datetime):
			# Shown in the zone the config names, not the one the datetime happens to carry or
			# the host runs in: a host on UTC would otherwise print sunrise and sunset in UTC.
			if measurement.tzinfo is not None and (zone := userConfig.tz) is not None:
				measurement = measurement.astimezone(zone)
			formatString = self.formatString or '%H:%M:%S'
			if formatString in ('escalate', 'escalate-short'):
				# Count down to a time key: the same stepped duration as until() gives.
				current = Now.now()
				if measurement.tzinfo is None:
					current = current.replace(tzinfo=None)
				return formatEscalate((measurement - current).total_seconds(), short=formatString == 'escalate-short')
			if formatString in ('ago', 'until'):
				# A relative time, written by the same unit above the clock: "12 mins ago", or
				# "in 12 mins" for a time still to come. `until` reads the same way today.
				current = Now.now()
				if measurement.tzinfo is None:
					current = current.replace(tzinfo=None)
				seconds = (current - measurement).total_seconds()
				try:
					return f'{Second(seconds).auto:ago}'
				except Exception as e:  # noqa: BLE001 - a bad value must not break a paint
					log.warning(f'could not write {measurement!r} as a relative time: {e!r}')
			try:
				return f'{measurement:{formatString}}'.lower()
			except ValueError:
				print(f'Invalid format string: {formatString}')
				return f'{measurement:%H:%M:%S}'.lower()
		elif measurement is None:
			return None
		if (not measurement) and self.nullValue is not None:
			return self.nullValue
		if isinstance(measurement, float):
			# A plain number (a ratio such as gust / wind) has no unit to carry the precision, so the display applies it;
			# with none set it keeps two decimals, not every digit of the float.
			if (precision := self.precision) is not Unset:
				return f'{measurement:.{int(precision)}f}'
			return f'{measurement:.2f}'.rstrip('0').rstrip('.') or '0'
		return str(measurement).strip() or self.nullValue

	@StateProperty(key='null', default=None, after=updateLabels)
	def nullValue(self) -> str | None:
		try:
			return self.__null
		except AttributeError:
			return None

	@nullValue.setter
	def nullValue(self, value: str | None):
		self.__null = value

	@StateProperty(default=None)
	def convertTo(self) -> Type[Measurement] | None:
		try:
			return self.__convertTo
		except AttributeError:
			return None

	@convertTo.setter
	def convertTo(self, value: Type[Measurement] | None):
		self.__convertTo = value

	@convertTo.decode
	def convertTo(self, value: str) -> Type[Measurement] | Type[timedelta]:
		match value:
			case 'relative-time' | 'relative-date' | 'relative-timestamp':
				return Second
			case _:
				return autoMeasurement(value)

	@convertTo.encode
	def convertTo(self, value: Type[Measurement]) -> str | None:
		# TODO: Add support for writing 'relative-time' and 'relative-date'
		match value:
			case type() if issubclass(value, Measurement):
				return value.unit or value.id
			case Measurement():
				return type(value).unit or type(value).id
			case timedelta():
				return 'relative-timestamp'
			case _:
				return None


def withoutUnit(self):
	return self.value['@withoutUnit']


@DebugPaint
class DisplayLabel(Display, MeasurementDisplayProperties):
	"""
  display:
    unitSize: 0.9
    valueLabel:
      alignment: center
      margins: 0%, 0%, 0%, 0%
    unitLabel:
      alignment: top
      margins:
        top: 0%
        right: 10px
        bottom: 0%
        left: 0%
	"""

	__exclude__ = {'items', 'geometry', 'locked', 'frozen', 'movable', 'resizable', 'text'}

	deletable = False

	def delete(self):
		self._cancelUnitRefresh()
		super().delete()

	class UnitLabel(Label, tag=...):
		deletable = False

		__exclude__ = {'items', 'geometry', 'locked', 'frozen', 'movable', 'resizable', 'text'}

		class TextBox(Label.TextBox):

			@property
			def limitRect(self):
				if self.surface.parent.displayProperties.unitPosition is DisplayPosition.FloatUnder:
					return self.parent.parent.valueTextBox.unitSpace
				return super().limitRect

			@defer(pool_attr='action_pool')
			def updateTransform(self, rect: QRectF = None, updateShared: bool = True, updatePath: bool = True, reason: str = None, *args):
				super().updateTransform(rect, updateShared, updatePath, reason=reason, *args)
				display = self.surface.parent
				if display.displayProperties.unitPosition is DisplayPosition.FloatUnder:
					display._syncFloatUnderPair(self)

		# Section UnitLabel
		def __init__(self, *args, **kwargs):
			super().__init__(*args, **kwargs)
			self.textBox.setTextAccessor(self.unitText)

		def unitText(self) -> str:
			value = self.localGroup.value
			if isinstance(value, _OBSERVATION_VALUE_TYPES):
				value = value.value
			return getattr(value, 'unit', '')

		# @property
		# def marginRect(self) -> QRectF:
		# 	return super().marginRect()

		@property
		def isEmpty(self):
			return False

	class ValueLabel(Label, tag=...):

		__defaults__ = {
			'weight': FontWeight.Regular,
		}

		__exclude__ = {..., 'format-hint'}

		class TextBox(Label.TextBox):

			def tailRun(self) -> tuple[str, float] | None:
				"""The unit as a smaller run on the value's baseline when `unitPosition` is `baseline`."""
				try:
					display = self.surface.parent
					props = display.displayProperties
					if props.unitPosition is not DisplayPosition.Baseline:
						return None
					unit = props.unitTail(display.measurement)
					if not unit:
						return None
					size = props.unitSize
					ratio = float(size) if size is not None and 0 < float(size) <= 1 else props.baselineUnitRatio
					return unit, ratio
				except (AttributeError, TypeError, ValueError):
					return None

			@property
			def tierHeight(self) -> float:
				"""The box height this value would have with no unit beside it, which picks its size-group tier.

				A split unit takes a share of the display, so a value with a unit line has a shorter box than one
				without. The tier key must not follow that, or the two land in different tiers and different sizes.
				"""
				height = self.suggestedFontPixelSize
				try:
					share = float(self.surface.geometry.relativeHeight)
				except (AttributeError, TypeError, ValueError):
					return height
				return height / share if 0.2 < share < 1 else height

			@property
			def _formatHint(self) -> str | None:
				"""The string the value is sized against: an explicit hint if one was set, else the widest the display can show."""
				if explicit := getattr(self, '_explicitHint', None):
					return explicit
				try:
					return self.surface.parent.valueHint(QFont(self._font))
				except AttributeError:
					return None

			@_formatHint.setter
			def _formatHint(self, value: str | None):
				self._explicitHint = value

			@defer(pool_attr='action_pool')
			def updateTransform(self, rect: QRectF = None, updateShared: bool = True, updatePath: bool = True, reason: str = None, *args):
				super().updateTransform(rect, updateShared, updatePath, reason=reason, *args)
				display = self.surface.parent
				if display.displayProperties.unitPosition is DisplayPosition.FloatUnder:
					display._syncFloatUnderPair(self)

		# @cached_property
		# def marginRect(self) -> QRectF:
		# 	rect = super().marginRect
		# 	if p := self.parent:
		# 		if (u := p.displayProperties.unitSize_px) and p.displayProperties.unitPosition is DisplayPosition.FloatUnder:
		# 			r = QRectF(rect)
		# 			rr = self.rect()
		# 			r.setBottom(rr.bottom() - u - p.displayProperties.floatingOffset_px)
		# 			return r
		# 	return rect

		@property
		def unitSpace(self) -> QRectF:
			labelRect = self.mapRectFromScene(self.textBox.sceneLimitRect)
			textRect = self.mapRectFromScene(self.textBox.sceneBoundingRect())
			ownRect = self.rect()
			ownRect.setTop(textRect.bottom() + self.parent.floatingOffset_px)

			if (display_props := self.parent.displayProperties).unitPosition is DisplayPosition.FloatUnder:
				# unitSize_px is None when no explicit unit size is configured
				# (the default 20% ratio reads back as None). Fall back to that
				# default band instead of filling to the label's bottom, which
				# would size the unit at ~half the panel - nearly as big as the
				# value.
				unitSize = display_props.unitSize_px or labelRect.height() * float(display_props.default_unit_ratio)
				if ownRect.top() + unitSize < labelRect.bottom():
					ownRect.setBottom(ownRect.top() + unitSize)
				else:
					ownRect.setBottom(labelRect.bottom())

			return ownRect

	# Section DisplayLabel
	def __init__(self, *args, **kwargs):
		self.displayProperties = self
		super().__init__(*args, **kwargs)
		self.displayType = DisplayType.Text
		self.setFlag(QGraphicsItem.ItemIsSelectable, False)
		self.setFlag(QGraphicsItem.ItemIsFocusable, False)
		self.setAcceptDrops(False)

	def _syncFloatUnderPair(self, source: Text):
		"""Keep the value+unit text boxes centered as one block (unitPosition
		FloatUnder only).

		Both boxes' own updateTransform fully resets their transform from
		scratch and never combine=True's on top of a prior state, so whichever
		box last completes its own natural layout silently discards any
		correction previously applied to it here. Triggered from both
		ValueLabel.TextBox and UnitLabel.TextBox so the pair self-heals
		regardless of which one updates last; the other box is forced back to
		its own natural transform right before measuring so this always
		starts from a clean baseline instead of compounding on a stale
		correction (that compounding was why the pair visibly jumped to a bad
		position on every other refresh). The in-progress guard stops the two
		sides from re-triggering each other.
		"""
		if getattr(self, '_syncingFloatUnder', False):
			return
		value_text_box = self.valueTextBox.textBox
		unit_text_box = self.unitTextBox.textBox
		other = unit_text_box if source is value_text_box else value_text_box

		self._syncingFloatUnder = True
		try:
			# Both boxes start from their natural transform, not only `other`: a
			# value box that kept the shift of an earlier sync drifted a little
			# further on every call, so the result depended on how many times the
			# pair had been synced.
			Text.updateTransform.__wrapped__(other, updatePath=False, updateShared=False, reason='float-under-sync')
			Text.updateTransform.__wrapped__(source, updatePath=False, updateShared=False, reason='float-under-sync')

			value_scene_rect = value_text_box.scenePath().boundingRect()
			unit_scene_rect = unit_text_box.scenePath().boundingRect()

			# bbox(A | B) == bbox(A) | bbox(B) - union the (cheap) rects
			# rather than the paths; QPainterPath.united() is a full boolean
			# clip over glyph curves and can be pathologically slow.
			target_center = value_scene_rect.center()
			current_center = (value_scene_rect | unit_scene_rect).center()

			transform = QTransform()
			transform.translate(target_center.x() - current_center.x(), target_center.y() - current_center.y())

			unit_text_box.setTransform(transform, combine=True)
			value_text_box.setTransform(transform, combine=True)
		finally:
			self._syncingFloatUnder = False

	def _init_args_(self, *args, **kwargs) -> None:
		# self._valueTextBox = Label(self)
		# self._unitTextBox = UnitLabel(self, self._valueTextBox)
		super()._init_args_(*args, **kwargs)
		# box = self.valueTextBox
		# text_box = self.unitTextBox
		# self.splitter = MeasurementUnitSplitter(surface=self, value=box, unit=text_box)

	def _debug_paint(self, painter: QPainter, option: QStyleOptionGraphicsItem, widget):
		Label._debug_paint(self, painter, option, widget)
		self._normal_paint(painter, option, widget)
		value_rect = self.valueTextBox.marginRect
		unit_rect = self.valueTextBox.unitSpace
		addRect(painter, rect=unit_rect, color=Qt.blue, label_text='unit_rect')

	def setUnitPosition(self, value: DisplayPosition):
		self.displayProperties.unitPosition = value
		if isinstance(value, str):
			value = DisplayPosition[value]
		if not isinstance(value, DisplayPosition):
			raise TypeError('titlePosition must be a DisplayPosition')
		if value.casefold() in {'left', 'right'}:
			self.splitter.location = LocationFlag.Vertical
			clearCacheAttr(self.splitter, 'cursor')
			self.splitter.resetPath()
		try:
			self.splitter.setGeometries()
		except Exception as e:
			pass
		self.refresh()

	def contextMenuEvent(self, event):
		event.ignore()
		return

	@StateProperty(key='valueLabel', sortOrder=0, allowNone=False, default=Stateful, dependencies={'geometry'})
	def valueTextBox(self) -> ValueLabel:
		return self._valueTextBox

	@valueTextBox.setter
	def valueTextBox(self, value: ValueLabel):
		self._valueTextBox = value

	@valueTextBox.factory
	def valueTextBox(self) -> ValueLabel:
		label = DisplayLabel.ValueLabel(self)
		label.textBox.setValueAccessor(lambda: self.parent.value)
		label.textBox.setTextAccessor(lambda: self.displayProperties.text)
		return label

	@StateProperty(key='unitLabel', allowNone=False, default=Stateful, dependencies={'geometry', 'value'})
	def unitTextBox(self) -> UnitLabel:
		return self._unitTextBox

	@unitTextBox.setter
	def unitTextBox(self, value: UnitLabel):
		self._unitTextBox = value

	@unitTextBox.factory
	def unitTextBox(self) -> UnitLabel:
		label = DisplayLabel.UnitLabel(self, self.valueTextBox)
		return label

	@StateProperty(dependencies={'geometry'})
	def splitter(self) -> MeasurementUnitSplitter:
		return self._splitter

	@splitter.setter
	def splitter(self, value: MeasurementUnitSplitter):
		self._splitter = value

	@splitter.factory
	def splitter(self) -> MeasurementUnitSplitter:
		return MeasurementUnitSplitter(surface=self, value=self.valueTextBox, unit=self.unitTextBox)

	@property
	def type(self):
		return self.displayProperties.displayType

	@property
	def value(self) -> ObservationValue | None:
		return self.parent.value

	def mouseDoubleClickEvent(self, mouseEvent: QGraphicsSceneMouseEvent):
		return mouseEvent.ignore()

	# @thread_safe
	def refresh(self):
		self.valueTextBox.textBox.refresh()
		self.unitTextBox.textBox.refresh()
		self.splitter.updateUnitDisplay()

	def hideUnit(self):
		self.displayProperties.unitPosition = DisplayPosition.Hidden
		self.splitter.updateUnitDisplay()

	def showUnit(self):
		self.displayProperties.unitPosition = DisplayPosition.Auto
		self.splitter.updateUnitDisplay()

	def toggleUnit(self):
		if self.displayProperties.unitPosition == DisplayPosition.Hidden:
			self.showUnit()
		else:
			self.hideUnit()
