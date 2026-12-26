"""What every instrument shares: its readings, the theme's colours, a unit of length, and ink kept apart from light."""
from __future__ import annotations

import time
from datetime import datetime
from typing import Optional

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QGraphicsItem

from LevityDash.lib.log import LevityPluginLog
from LevityDash.lib.stateful import StateProperty
from LevityDash.lib.ui.colors import theme
from LevityDash.lib.ui.frontends.PySide.Modules.Panel import Panel
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.polar.feed import openCurrent, openFeed
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.polar.series import Series
from LevityDash.lib.utils.shared import now as localNow

__all__ = ['Instrument', 'mix', 'oneOf', 'withAlpha']

log = LevityPluginLog.getChild('Instruments')

#: The design units a dashboard is high. Every length an instrument draws is in these, so a board looks the same at any size.
DESIGN_HEIGHT = 900.0


def withAlpha(color: QColor, alpha: float) -> QColor:
	out = QColor(color)
	out.setAlphaF(max(0.0, min(1.0, alpha * color.alphaF())))
	return out


def mix(a: QColor, b: QColor, t: float) -> QColor:
	"""`a` at 0, `b` at 1, straight through sRGB."""
	t = max(0.0, min(1.0, t))
	return QColor.fromRgbF(*(x + (y - x) * t for x, y in zip(a.getRgbF(), b.getRgbF())))


def oneOf(name: str, value, allowed: tuple):
	"""`value` if a setting may take it. For setters: a word in a file reaches them without passing a `decode`."""
	if value not in allowed:
		raise ValueError(f'{name} is one of {", ".join(allowed)}, not {value!r}')
	return value


class Instrument(Panel, tag='instrument'):
	"""A drawn reading. A subclass names its readings in `__init__`-time properties, then writes:

	- `paintInk(painter, rect)`: text, ticks and rules that give no light;
	- `paintLight(painter, rect)`: lit marks. On a slab wall they are drawn by the wall, inside the glass, and light the
	  slabs around them; anywhere else they are simply painted under the ink.

	Both get a painter in item coordinates scaled so that 1 = one design unit (a 900th of the dashboard's height), and
	the item's rectangle in those units. Neither may touch the scene.
	"""
	__exclude__ = {..., 'items'}
	_acceptsChildren = False
	#: Seconds between repaints for an instrument that moves with the clock; 0 for none. Counted from the full minute, so
	#: every instrument of a wall moves at once and its glass is drawn once.
	clockSeconds = 0

	def __init__(self, *args, **kwargs):
		self._follows: dict[str, object] = {}
		self._followText: dict[str, Optional[str]] = {}
		self._currents: dict[str, object] = {}
		self._font = None
		self._paintError = None
		super().__init__(*args, **kwargs)
		self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemHasNoContents, False)
		self._tick = None
		if self.clockSeconds:
			self._tick = QTimer(singleShot=True)
			self._tick.setTimerType(Qt.TimerType.PreciseTimer)  # a coarse one may fire seconds early, before the minute turns
			self._tick.timeout.connect(self._ticked)
			self._waitForTick()
		self.connectReadings()

	def _waitForTick(self):
		self._tick.start(int((self.clockSeconds - time.time() % self.clockSeconds) * 1000) + 40)

	def _ticked(self):
		self._waitForTick()
		self.changed()

	# -- readings --

	def connectReadings(self) -> None:
		"""Open what the settings name: `self.follow(name, text)` for a series, `self.followNow(name, key)` for one value.
		Called at the end of `__init__` and after a key changes, so it must be safe to call twice."""

	def follow(self, name: str, text: Optional[str]) -> None:
		"""Follow a key, or an expression over keys, as a whole series (`self.series(name)`)."""
		if self._followText.get(name) == text:
			return
		self._drop(name)
		self._followText[name] = text
		if text:
			try:
				self._follows[name] = openFeed(text, self.changed)
			except Exception as error:  # noqa: BLE001 - a bad key must not abort the dashboard load
				log.warning(f'{type(self).__name__} {name} {text!r}: {error!r}; it shows no data')

	def followNow(self, name: str, key: Optional[str]) -> None:
		"""Follow one plain key's current value as the source holds it, text included (`self.current(name)`)."""
		if self._followText.get(name) == key:
			return
		self._drop(name)
		self._followText[name] = key
		if key:
			def got(value, name=name):
				self._currents[name] = value
				self.changed()
			try:
				feed = self._follows[name] = openCurrent(key, got)
				self._currents[name] = feed.get() if feed.opened else None
			except Exception as error:  # noqa: BLE001
				log.warning(f'{type(self).__name__} {name} {key!r}: {error!r}; it shows no data')

	def _drop(self, name: str) -> None:
		feed = self._follows.pop(name, None)
		self._currents.pop(name, None)
		if feed is not None:
			feed.close()

	def series(self, name: str) -> Series:
		feed = self._follows.get(name)
		return getattr(feed, 'series', None) or Series()

	def current(self, name: str):
		value = self._currents.get(name)
		return None if type(value).__name__ == 'UnsetType' else value

	@staticmethod
	def now() -> datetime:
		return localNow()

	# -- the wall --

	@property
	def wall(self):
		"""The `slab-wall` this sits on, or None."""
		item = self.parentItem()
		while item is not None:
			if getattr(item, 'isSlabWall', False):
				return item
			item = item.parentItem()
		return None

	def changed(self, *_):
		"""A reading, a setting or the clock moved: repaint, and have the wall look at the light again."""
		if (wall := self.wall) is not None:
			wall.inkChanged(self)   # painted together with the glass that shows the same reading
			wall.lightChanged(self)
		else:
			self.update()

	@property
	def unit(self) -> float:
		"""Item pixels per design unit."""
		if (wall := self.wall) is not None:
			return max(wall.unit, 1e-6)
		scene = self.scene()
		height = scene.sceneRect().height() if scene is not None else 0
		return height / DESIGN_HEIGHT if height > 0 else 1.0

	# -- colours and type --

	@property
	def day(self) -> bool:
		"""True on a light theme: dark ink on pale glass."""
		return theme.active().mode == 'light'

	@staticmethod
	def token(name: str, fallback: str = 'text') -> QColor:
		"""A colour of the active theme (`live`, `warm`, `water`, `text`, ...), or `fallback` when it has no such token."""
		from LevityDash.lib.ui.colors import Color
		try:
			return QColor(Color.role(name).QColor)
		except Exception:  # noqa: BLE001 - a theme need not define an instrument's own tokens
			return QColor(Color.role(fallback).QColor)

	def ink(self, alpha: float = 1.0) -> QColor:
		return withAlpha(self.token('text'), alpha)

	def font(self, size: float, weight: int = 450, spacing: float = 0.0) -> QFont:
		"""The instrument's type at `size` design units (the painter is already scaled)."""
		family = self._font or theme.active().resolve('$display', 'fonts')
		font = QFont(str(family))
		font.setPixelSize(100)  # drawn as a path scaled to size, so small sizes keep their exact width
		font.setWeight(QFont.Weight(int(weight)))
		font.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
		if spacing:
			font.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, spacing * 100 / size)
		return font

	def textWidth(self, text: str, size: float, weight: int = 450, spacing: float = 0.0) -> float:
		return QFontMetricsF(self.font(size, weight, spacing)).horizontalAdvance(text) * size / 100

	def text(self, painter: QPainter, text: str, x: float, baseline: float, size: float, weight: int = 450, color: Optional[QColor] = None, align: str = 'left', spacing: float = 0.0) -> float:
		"""Draw `text` with its baseline at `baseline`; `align` is where `x` is (left, center, right). The width comes back."""
		font = self.font(size, weight, spacing)
		width = QFontMetricsF(font).horizontalAdvance(text) * size / 100
		if align == 'center':
			x -= width / 2
		elif align == 'right':
			x -= width
		path = QPainterPath()
		path.addText(QPointF(0, 0), font, text)
		painter.save()
		painter.translate(x, baseline)
		painter.scale(size / 100, size / 100)
		painter.fillPath(path, color if color is not None else self.ink())
		painter.restore()
		return width

	# -- painting --

	def paintInk(self, painter: QPainter, rect: QRectF) -> None:
		...

	def paintLight(self, painter: QPainter, rect: QRectF) -> None:
		...

	def _painted(self, painter: QPainter, *parts) -> None:
		unit = self.unit
		rect = QRectF(self.rect())
		if rect.width() < 2 or rect.height() < 2:
			return
		painter.save()
		try:
			painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
			painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
			painter.translate(rect.topLeft())
			painter.scale(unit, unit)
			area = QRectF(0, 0, rect.width() / unit, rect.height() / unit)
			for part in parts:
				painter.save()
				try:
					part(painter, area)
				finally:
					painter.restore()
		except Exception as error:  # noqa: BLE001 - a paint error must not take the dashboard down
			if self._paintError != repr(error):
				self._paintError = repr(error)
				log.exception(f'{type(self).__name__} failed to paint: {error!r}')
		finally:
			painter.restore()

	def drawLight(self, painter: QPainter) -> None:
		"""For the wall: the lit marks alone, `painter` in this item's coordinates."""
		self._painted(painter, self.paintLight)

	def paint(self, painter: QPainter, option, widget=None):
		if self.wall is not None:
			self._painted(painter, self.paintInk)
		else:
			self._painted(painter, self.paintLight, self.paintInk)

	@property
	def isEmpty(self) -> bool:
		return False

	def delete(self):
		for name in list(self._follows):
			self._drop(name)
		if self._tick is not None:
			self._tick.stop()
		return super().delete()

	@StateProperty(key='font', default=None, after=changed)
	def fontFamily(self) -> Optional[str]:
		"""The type family; the theme's `display` font when unset."""
		return self._font

	@fontFamily.setter
	def fontFamily(self, value: Optional[str]):
		self._font = value
