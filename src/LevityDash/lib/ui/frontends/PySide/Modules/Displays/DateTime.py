import os
import re
from functools import cached_property
from platform import system as syscheck
from types import SimpleNamespace
from typing import ClassVar, List

from PySide6.QtCore import QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainterPath, QPen
from PySide6.QtWidgets import QGraphicsPathItem
from shiboken6 import isValid
from PySide6.QtWidgets import QDialog, QInputDialog
from datetime import datetime, timedelta
from time import strftime

from LevityDash import LevityDashboard
from LevityDash.lib.stateful import StateProperty
from LevityDash.lib.ui.frontends.PySide import app, UILogger as guiLog
from LevityDash.lib.ui.frontends.PySide.texteffect import timed as _timed
from LevityDash.lib.ui.frontends.PySide.Modules.Displays import Label
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.Text import ScaleType, Text
from LevityDash.lib.ui.frontends.PySide.Modules.Menus import TimeContextMenu
from LevityDash.lib.ui.frontends.PySide.Modules.Panel import Panel
from LevityDash.lib.ui.frontends.PySide.utils import itemLoader
from LevityDash.lib.utils.stardate import formatTime
from LevityDash.lib.utils.shared import connectSignal, disconnectSignal, levenshtein, Now

__all__ = ['ClockComponent', 'Clock']
log = guiLog.getChild(__name__)


class ClockComponent(Label, tag=...):
	__hourlyFormats__: ClassVar[set[str]] = {'%h', '%I', '%p'}
	_text: str
	_acceptsChildren = False
	savable = True

	__defaults__ = {
		'format':  '%-I:%M',
		'margins': ('0.25mm', '0.25mm', '0.25mm', '0.25mm'),
		'text-scale-type': ScaleType.fill
	}

	__exclude__ = {'text'}

	class ClockTextBox(Text):
		_scaleType = ScaleType.fill
		#: `format-hint` as written: a text, or several of different lengths, of which the one as long as the time counts.
		_formatHints = None

		@property
		def _formatHint(self):
			hints = self._formatHints
			if not isinstance(hints, (list, tuple)):
				return hints
			shown = len(self._specText if self._specText is not None else self.text or '')
			return min(hints, key=lambda hint: (abs(len(hint) - shown), -len(hint)), default=None)

		@_formatHint.setter
		def _formatHint(self, value):
			self._formatHints = value

		@property
		def value(self) -> Now:
			return Now()

		@value.setter
		def value(self, value):
			pass

		def _format_value_func(self, *args, **kwargs) -> str:
			offset = self.parent.offsetSeconds
			format = self.parent.format
			if '%{' in format:
				return formatTime(format, datetime.now().astimezone() + timedelta(seconds=offset))
			return (datetime.now().astimezone() + timedelta(seconds=offset)).strftime(format) if offset else strftime(format)

	TextBox = ClockTextBox

	def __init__(self, parent: Panel, *args, **kwargs):
		"""
		:param parent:
		:type Clock:
		:param format:
		:type str:
		:param filters:
		:type list[str|Callable]:
		"""
		# formatStr = kwargs.pop('format', None)
		# if syscheck() == 'Windows':
		# 	formatStr = formatStr.replace('%-', '%#')
		#
		# self._format = formatStr

		# text = strftime(formatStr)
		# The `format` property's setter connects `setTime` to whichever clock signal the format needs; connecting
		# here as well left the clock listening twice, so a tick rebuilt the text a second time and that second
		# rebuild stopped the `change-animation` the first one had just started (same text, nothing to animate).
		super(ClockComponent, self).__init__(parent, *args, **kwargs)

	#: Seconds after a tick that the next change's geometry is made (the melt's shapes and normal maps, on a worker).
	BAKE_AFTER = float(os.environ.get('LEVITY_MELT_BAKE_AFTER', '12'))

	def textAt(self, extra: float) -> str:
		"""What the clock will read `extra` seconds from now (its offset included), filters applied."""
		box = self.textBox
		moment = datetime.now().astimezone() + timedelta(seconds=self.offsetSeconds + extra)
		text = formatTime(self.format, moment) if '%{' in self.format else moment.strftime(self.format)
		for filterFunc in box.enabledFilters:
			text = filterFunc(text)
		return text

	def _scheduleBake(self):
		"""Make the next change ahead of it, `BAKE_AFTER` seconds from now: its text is known, so the melt's shapes and
		normal maps are made on a worker in the quiet before the tick and the tick only lights them."""
		if self.BAKE_AFTER <= 0 or self.timer is LevityDashboard.clock.second:
			return
		timer = self.__dict__.get('_bakeTimer')
		if timer is None:
			timer = self._bakeTimer = QTimer()   # a graphics item is not a QObject: the timer is held, not parented
			timer.setSingleShot(True)
			timer.timeout.connect(self._bake)
		timer.start(int(self.BAKE_AFTER * 1000))

	def _bake(self):
		box = self.textBox
		if not isValid(box) or box.scene() is None:
			return
		now = datetime.now()
		if self.timer is LevityDashboard.clock.minute:
			wait = 60 - (now.second + now.microsecond / 1e6)
		else:
			wait = 3600 - (now.minute * 60 + now.second + now.microsecond / 1e6)
		try:
			text = self.textAt(wait + 0.5)
		except Exception:  # noqa: BLE001 - a format this cannot read ahead is made when it comes
			return
		if isinstance(box._formatHints, (list, tuple)) and len(text or '') != len(box.text or ''):
			return   # the digits change size with the hint, so the outline made now would not be the one that comes
		if text and text != getattr(box, '_builtText', None):
			box.prebakeChange(text)

	def connectTimer(self):
		connectSignal(self.timer, self.setTime)

	def disconnectTimer(self):
		disconnectSignal(self.timer, self.setTime)

	@property
	def timer(self) -> Signal:
		matches = re.finditer(r"\%-?\w", self.format, re.MULTILINE)
		matches = {x.group().replace('-', '').lower() for x in matches}
		if '%s' in matches:
			return LevityDashboard.clock.second
		elif '%m' in matches:
			return LevityDashboard.clock.minute
		elif self.__hourlyFormats__.intersection(matches):
			return LevityDashboard.clock.hour
		else:
			return LevityDashboard.clock.minute

	@_timed('clock-tick', lambda self: f'{self.format} {self.textBox.text}')
	def setTime(self, *args):
		box = self.textBox
		# A tick that leaves the text as it was (a stardate or a week number on a minute tick) rebuilt the outline, refit its
		# size group and repainted anyway: ~65 ms each on the 2014 display (12-08).
		try:
			shown = box._format_value_func()
		except Exception:  # noqa: BLE001 - let the full update deal with it
			shown = None
		if shown is not None and shown == getattr(box, '_tickText', None) and box.path() is not None and not box.path().isEmpty():
			return
		# the width this text was last laid out for; `text` is worked out from the clock, so it is already the new one here
		before = getattr(box, '_laidOutLength', None)
		box._tickText = shown
		self.textBox.updateText()
		self._scheduleBake()
		box._laidOutLength = now = len(shown if shown is not None else (box.text or ''))
		# A time sized by its text in a flex stack (`basis: auto`, no `format-hint`) grows a digit at 10:00 and loses
		# one at 1:00: the stack shares the line again so the group stays centred on what is drawn. So does one whose hint
		# goes by the text's length.
		if now != before and (not box._formatHint or isinstance(box._formatHints, (list, tuple))):
			if callable(relayout := getattr(self.parentItem(), 'setGeometries', None)) and getattr(self.parentItem(), 'usesCssLayout', False):
				relayout()

	@StateProperty(sortOrder=0, required=True, allowNone=False, default='%-I:%M')
	def format(self) -> str:
		return self._format

	@format.setter
	def format(self, value: str):
		disconnectSignal(self.timer, self.setTime)
		self._format = value
		connectSignal(self.timer, self.setTime)

	@format.after
	def format(self):
		self.textBox.updateText()
		self._scheduleBake()

	# A property of its own: Label's reads the hint in force, which would be saved in place of the list.
	@StateProperty(key='format-hint', default=None)
	def formatHint(self) -> str | list:
		"""What the text is sized for: the widest time it shows (`'10:00'`), so its size never changes; or a list of texts of
		different lengths (`['0:00', '10:00']`), and the one as long as the time counts: one-digit hours are then drawn larger,
		and the size changes at 10:00 and 1:00."""
		return self.textBox._formatHints

	@formatHint.setter
	def formatHint(self, value):
		self.textBox._formatHints = [str(hint) for hint in value] if isinstance(value, (list, tuple)) else value

	_offset: float = 0.0

	@property
	def offsetSeconds(self) -> float:
		return self._offset

	@StateProperty(default=0.0, allowNone=False)
	def offset(self) -> float:
		"""Show the time this far from now: `3h`, `-90min`, or hours as a number. Used by a column that sits under a later time."""
		return self._offset / 3600

	@offset.setter
	def offset(self, value: float):
		self._offset = float(value) * 3600

	@offset.after
	def offset(self):
		self.textBox.updateText()

	@offset.decode
	def offset(value) -> float:
		if isinstance(value, (int, float)):
			return float(value)
		match = re.fullmatch(r'\s*([+-]?[\d.]+)\s*(h|hr|hours?|m|min|minutes?|s|sec|d|days?)?\s*', str(value).lower())
		if match is None:
			raise ValueError(f'clock offset must look like 3h, -90min or a number of hours, not {value!r}')
		hours = {None: 1, 'h': 1, 'hr': 1, 'hour': 1, 'hours': 1, 'm': 1 / 60, 'min': 1 / 60, 'minute': 1 / 60, 'minutes': 1 / 60,
			's': 1 / 3600, 'sec': 1 / 3600, 'd': 24, 'day': 24, 'days': 24}[match[2]]
		return float(match[1]) * hours

	@offset.encode
	def offset(value: float) -> str:
		return f'{value:g}h'

	def setFormat(self):
		dialog = QInputDialog()
		dialog.setInputMode(QInputDialog.TextInput)
		dialog.setLabelText('Format:')
		dialog.setTextValue(self.format)
		dialog.setWindowTitle('Custom Format')
		dialog.setWindowModality(Qt.WindowModal)
		dialog.setModal(True)
		dialog.exec_()
		if dialog.result() == QDialog.Accepted:
			format = dialog.textValue()
		self.format = format
		self.update()

	@property
	def name(self):
		return self.format


class MinuteProgress(QGraphicsPathItem):
	"""A thin arc round the clock's edge that sweeps once a minute, smoothly and without second digits."""

	def __init__(self, parent, width: float, color, inset: float, radius: float):
		super().__init__(parent)
		self.setPen(QPen(color, max(1.0, width), Qt.SolidLine, Qt.RoundCap))
		self.setBrush(Qt.BrushStyle.NoBrush)
		self.inset = inset
		self.radius = radius
		self._timer = QTimer()  # a graphics item is not a QObject: the timer is held, not parented
		self._timer.setInterval(40)  # ~25 frames a second: a sweep this slow needs no more
		self._timer.timeout.connect(self.tick)
		self._timer.start()
		self.tick()

	def tick(self) -> None:
		parent = self.parentItem()
		if parent is None or parent.scene() is None:
			self._timer.stop()
			return
		now = datetime.now()
		fraction = (now.second + now.microsecond / 1e6) / 60.0
		rect = self.parentItem().boundingRect().adjusted(self.inset, self.inset, -self.inset, -self.inset)
		if rect.width() <= 2 or rect.height() <= 2:
			return
		path = QPainterPath()
		path.arcMoveTo(rect, 90)
		path.arcTo(rect, 90, -360.0 * fraction)  # clockwise from the top, the length of the minute so far
		self.setPath(path)


class Clock(Panel, tag='clock'):
	defaultStackType = ClockComponent

	def __init__(self, *args, **kwargs):
		super(Clock, self).__init__(*args, **kwargs)

	@StateProperty(key='progress', default=None, allowNone=True)
	def progress(self) -> dict | None:
		"""`true`, or `{width: 1.5, color: '#fff4', inset: 3}`: a thin arc round the clock that sweeps once a minute.

		Smooth, no second digits: the arc's length is the share of the minute gone, redrawn 25 times a second."""
		return getattr(self, '_progressItem', None)

	@progress.setter
	def progress(self, value):
		item = getattr(self, '_progressItem', None)
		if item is not None:
			item.setParentItem(None)
			self._progressItem = None
		if not value:
			return
		options = value if isinstance(value, dict) else {}
		short = min(self.boundingRect().width(), self.boundingRect().height()) or 200.0
		width = float(options.get('width', max(1.0, 0.012 * short)))
		inset = float(options.get('inset', 2.0 + width))
		color = QColor(options.get('color', '#ffffff'))
		color.setAlphaF(float(options.get('alpha', 0.35)))
		self._progressItem = MinuteProgress(self, width, color, inset, 0.0)

	@StateProperty
	def items(self) -> List[ClockComponent]:
		pass

	@items.setter
	def items(self, value):
		self.geometry.updateSurface()
		if isinstance(value, dict):
			raise ValueError('Clock items must be a list of dictionaries')
		existing = self.items if 'items' in self._set_state_items_ else []
		existingNonClocks = [x for x in existing if not isinstance(x, ClockComponent)]
		existingClocks = [x for x in existing if isinstance(x, ClockComponent)]
		others = []
		for item in value:
			ns = SimpleNamespace(**item)
			match item:
				case {'format': _, **rest} | {'type': 'clock', **rest}:
					match existingClocks:
						case []:
							ClockComponent(self, **item)
						case [ClockComponent(format=ns.format) as existingItem, *_]:
							existingClocks.remove(existingItem)
							existingItem.state = item
						case [*_]:
							closestMatch = min(existingClocks, key=lambda x: (
								x.geometry.scoreSimilarity(ns.geometry), levenshtein(x.format, ns.format)
							))
							closestMatch.state = item
							existingClocks.remove(closestMatch)
						case _:
							ClockComponent(self, **item)
				case {'type': _, **rest}:
					others.append(item)
		# components the file no longer lists
		for leftover in existingClocks:
			from LevityDash.lib.ui.frontends.PySide import itemLifetime
			itemLifetime.dispose(leftover)
		itemLoader(self, others, existingNonClocks)

	@property
	def name(self):
		if self._name is None:
			return f'ClockPanel 0x{self.uuidShort}'
		return self._name

	@name.setter
	def name(self, value):
		if value is not None:
			self._name = str(value)

	@cached_property
	def contextMenu(self):
		return TimeContextMenu(self)

	def addItem(self, format: str):
		item = ClockComponent(parent=self, format=format)

	def addCustom(self):
		dialog = QInputDialog()
		dialog.setInputMode(QInputDialog.TextInput)
		dialog.setLabelText('Format:')
		dialog.setTextValue('')
		dialog.setWindowTitle('Custom Format')
		dialog.setWindowModality(Qt.WindowModal)
		dialog.setModal(True)
		dialog.exec_()
		if dialog.result() == QDialog.Accepted:
			format = dialog.textValue()
		item = ClockComponent(parent=self, format=format)
