"""A stack whose children are ranked by a value: `type: sorted-stack`.

Each child names the value it is ranked by with `sort-key:` (a key or an expression). The stack keeps
the children in one list, sorted by that value, and only ever moves them: a row is made once and
translated to its new slot when the order changes, so nothing is rebuilt or drawn twice.

```yaml
- type: sorted-stack
  order: desc               # desc (default) or asc
  limit: 5                  # most rows drawn; the rest are hidden (unset: all)
  scale: shared             # shared (descendant bars share one maximum), each or fixed
  transition: 350ms         # how long a row takes to glide to its new slot (0: jump)
  stale-after: 15m          # no value for this long: the list dims and keeps its order
  items:
    - type: group
      sort-key: power.kitchen
      ...
    - type: group
      sort-key: power.garage
      ...
    - type: group              # `sort-other: true`: an aggregate row always placed last
      sort-other: true
      sort-key: power.office
      ...
```

A child whose `sort-key` has no value sorts last and shows whatever its displays show for a missing
reading (an empty bar, not zero). Ties keep the order they had before, and the first sort keeps
the file's order within a tie. `sort-other` children are never ranked: they sit after the ranked
rows and are drawn only when a ranked row is folded out by `limit`. The stack writes the sum of the
folded rows' sort keys into their `realtime` descendants, so an aggregate row shows the real total.

`when:` still hides a child (rows from numbered slots use it for slots the source has cleared); a
hidden child takes no slot and is not counted by `limit`.

Stale means no new value from any of the sort keys for `stale-after` (measured from load until the
first value). While stale the whole stack is dimmed (opacity 0.6) and its order is frozen; a fresh
value returns both.
"""
import math
import time
from typing import Any, Dict, List, Optional, Set

from PySide6.QtCore import QEasingCurve, QPointF, QTimer, QVariantAnimation
from PySide6.QtWidgets import QGraphicsItem
from PySide6.QtGui import QTransform

from LevityDash.lib.stateful import Binding, StateProperty
from LevityDash.lib.ui import UILogger as guiLog
from LevityDash.lib.ui.frontends.PySide.Modules.condition import parseSeconds
from LevityDash.lib.ui.frontends.PySide.Modules.Panel import Panel
from LevityDash.lib.ui.frontends.PySide.Modules.Containers.Stacks import Stack, StackedItem
from LevityDash.lib.utils.various import NoValue
from LevityDash.lib.valuesource import openValueSource
from qolkit import Unset

__all__ = ['SortedStack', 'SortedItem']

log = guiLog.getChild(__name__)

_ORDERS = ('desc', 'asc')
_SCALES = ('shared', 'each', 'fixed')
#: How dark a stale list is drawn (the same strength a stale reading uses).
STALE_OPACITY = 0.6
#: How much a row that has just appeared fades in, in seconds (0: no fade).
APPEAR_FADE = 0.25


def _oneOf(name: str, value, known) -> str:
	if not isinstance(value, str) or value.strip().casefold() not in known:
		raise ValueError(f'{name} is {value!r}; it is {", ".join(known[:-1])} or {known[-1]}')
	return value.strip().casefold()


def _number(value: Any) -> Optional[float]:
	"""A finite float from a reading, or None for a missing / non-numeric one."""
	if value is None or value is Unset or value is NoValue:
		return None
	try:
		number = float(value)
	except (TypeError, ValueError):
		return None
	return None if not math.isfinite(number) else number


class SortedItem(StackedItem):
	"""A child of a `sorted-stack`: the sort key it ranks by, or `sort-other` for the folded total."""

	__sort_type_cache__: Dict[type, type] = {}

	@classmethod
	def get_subclass(cls, sub_cls):
		if issubclass(sub_cls, cls):
			return sub_cls
		if (stacked := cls.__sort_type_cache__.get(sub_cls)) is None:
			cls.__sort_type_cache__[sub_cls] = stacked = type(
				f'Sorted{sub_cls.__name__}', (sub_cls, cls), {'type': StackedItem.type}
			)
		return stacked

	@StateProperty(key='sort-key', default=None, allowNone=True, sortOrder=2)
	def sortKey(self) -> Optional[str]:
		"""The key or expression whose value ranks this child. Missing or unset sorts last."""
		return getattr(self, '_sortKey', None)

	@sortKey.setter
	def sortKey(self, value):
		self._sortKey = value

	@sortKey.decode
	def sortKey(self, value) -> Optional[str]:
		if value is None:
			return None
		if not isinstance(value, str) or not value.strip():
			raise ValueError(f'sort-key must be a key or expression, not {value!r}')
		return value.strip()

	@StateProperty(key='sort-other', default=False, allowNone=False, sortOrder=2)
	def sortOther(self) -> bool:
		"""Place this child after the ranked rows and show the folded total (the sum of rows `limit` hides)."""
		return getattr(self, '_sortOther', False)

	@sortOther.setter
	def sortOther(self, value):
		self._sortOther = bool(value)


class SortedStack(Stack, tag='sorted-stack'):
	Item = SortedItem

	_order: List[Panel] = None
	_entries: Dict[Panel, dict] = None
	_animations: Dict[Panel, QVariantAnimation] = None
	_fadeBase: Dict[Panel, float] = None
	_drawn: Set[Panel] = None
	_othersApplied: Dict[Panel, str] = None

	def __init__(self, *args, **kwargs):
		self._order = []
		self._entries = {}
		self._animations = {}
		self._fadeBase = {}
		self._drawn = set()
		self._othersApplied = {}
		self._stale = False
		self._loading = False
		self._inLayout = False
		self._timer = QTimer()
		self._timer.timeout.connect(self._timerTick)
		super().__init__(*args, **kwargs)

	# Section properties

	@StateProperty(default='desc', allowNone=False, sortOrder=40)
	def order(self) -> str:
		"""Which end ranks first: `desc` (largest first, the default) or `asc` (smallest first)."""
		return getattr(self, '_sortOrder', 'desc')

	@order.setter
	def order(self, value: str):
		changed = getattr(self, '_sortOrder', 'desc') != value
		self._sortOrder = value
		if changed:
			self._refresh()

	@order.decode
	def order(self, value) -> str:
		return _oneOf('order', value, _ORDERS)

	@StateProperty(default=None, allowNone=True, sortOrder=41)
	def limit(self) -> int | None:
		"""Most ranked rows drawn; rows past it are hidden (unset means all)."""
		return getattr(self, '_sortLimit', None)

	@limit.setter
	def limit(self, value: Optional[int]):
		changed = getattr(self, '_sortLimit', None) != value
		self._sortLimit = value
		if changed:
			self._refresh()

	@limit.decode
	def limit(self, value):
		if value is None:
			return None
		if isinstance(value, bool) or not isinstance(value, (int, float)) or int(value) != value:
			raise ValueError(f'limit must be a whole number, not {value!r}')
		if int(value) < 1:
			raise ValueError(f'limit is {value:g}; it must be 1 or more')
		return int(value)

	@limit.encode
	def limit(self, value):
		return value

	@StateProperty(default='each', allowNone=False, sortOrder=42)
	def scale(self) -> str:
		"""`shared` makes every descendant bar share one maximum (the largest row value); `each` and `fixed`
		leave the bars' own ranges alone."""
		return getattr(self, '_sortScale', 'each')

	@scale.setter
	def scale(self, value: str):
		changed = getattr(self, '_sortScale', 'each') != value
		self._sortScale = value
		if changed:
			self._refresh()

	@scale.decode
	def scale(self, value) -> str:
		return _oneOf('scale', value, _SCALES)

	@StateProperty(key='stale-after', default=900.0, allowNone=True, sortOrder=43)
	def staleAfter(self) -> Optional[float]:
		"""Seconds without a new value from any sort key before the list dims and its order freezes.
		Write a duration such as `15m` or `90s`; null turns staleness off."""
		return getattr(self, '_staleAfter', 900.0)

	@staleAfter.setter
	def staleAfter(self, value: Optional[float]):
		self._staleAfter = value
		self._updateTimer()
		self._checkStale()

	@staleAfter.decode
	def staleAfter(self, value):
		if value is None:
			return None
		return parseSeconds(value, 900.0)

	@staleAfter.encode
	def staleAfter(self, value):
		return f'{value:g}s'

	@StateProperty(default=0.35, allowNone=False, sortOrder=44)
	def transition(self) -> float:
		"""Seconds a row takes to glide to its new slot; 0 jumps at once."""
		return getattr(self, '_sortTransition', 0.35)

	@transition.setter
	def transition(self, value: float):
		self._sortTransition = value

	@transition.decode
	def transition(self, value) -> float:
		return parseSeconds(value, 0.35)

	# Section state

	@property
	def ranked(self) -> List[Panel]:
		"""The children in rank order (including hidden ones), as last computed."""
		return list(self._order)

	@property
	def displayed(self) -> List[Panel]:
		"""The rows on screen: the first `limit` ranked rows, plus the `sort-other` row when it folds any."""
		return [child for child in self._order if child in self._drawn]

	@property
	def stale(self) -> bool:
		return self._stale

	# Section lifecycle

	def itemSetter(self, default_type, existing, preset, value):
		self._stopAnimations()
		self._releaseBindings()
		self._order = []
		self._drawn.clear()
		self._othersApplied.clear()
		super().itemSetter(default_type, existing, preset, value)
		self._order = [g.surface for g in self.geometries.values() if isinstance(g.surface, Panel)]
		self._bindAll()
		self._refresh(animate=False)

	def _bindAll(self) -> None:
		self._entries = {}
		self._loading = True
		try:
			for child in self._order:
				key = getattr(child, 'sortKey', None)
				entry = {'value': None, 'lastSeen': None, 'binding': None}
				self._entries[child] = entry
				if not key:
					continue
				source = openValueSource(
					key, f'sorted-stack sort-key', 'the row sorts last'
				)
				if source is None:
					continue
				entry['binding'] = Binding(source, lambda value, c=child: self._valueArrived(c, value))
		finally:
			self._loading = False

	def _releaseBindings(self) -> None:
		for entry in (self._entries or {}).values():
			binding = entry.get('binding')
			if binding is not None:
				try:
					binding.unlink()
				except Exception:
					log.debug('sorted-stack could not release a sort source', exc_info=True)
		self._entries = {}

	def _value(self, child: Panel) -> Optional[float]:
		return self._entries.get(child, {}).get('value')

	def _sortKey(self, child: Panel) -> Optional[str]:
		return getattr(child, 'sortKey', None)

	def _valueArrived(self, child: Panel, value: Any) -> None:
		entry = self._entries.get(child)
		if entry is None:
			return
		entry['value'] = _number(value)
		entry['lastSeen'] = time.monotonic()
		if self._loading:
			return
		self._checkStale()
		if not self._stale:
			self._refresh(animate=True)

	def _present(self, child: Panel) -> bool:
		return bool(child.condition.holds)

	def _isOther(self, child: Panel) -> bool:
		return bool(getattr(child, 'sortOther', False))

	def childConditionChanged(self, child: Panel) -> None:
		"""A row's `when:` changed (a slot appeared or cleared): rank and show what is left."""
		self._refresh(animate=True)

	def _timerTick(self) -> None:
		self._checkStale()

	def _updateTimer(self) -> None:
		stale_after = self.staleAfter
		if stale_after is None or stale_after <= 0:
			self._timer.stop()
			return
		interval = max(100, min(1000, int(stale_after * 250)))
		if self._timer.interval() != interval:
			self._timer.setInterval(interval)
		if self.scene() is not None and not self._timer.isActive():
			self._timer.start()

	def _checkStale(self) -> bool:
		stale_after = self.staleAfter
		seen = [entry['lastSeen'] for entry in (self._entries or {}).values() if entry.get('lastSeen') is not None]
		stale = stale_after is not None and bool(seen) and (time.monotonic() - max(seen)) > stale_after
		if stale != self._stale:
			self._stale = stale
			self.setOpacity(STALE_OPACITY if stale else 1.0)
		return bool(self._stale)

	# Section ranking and motion

	def setGeometries(self, *args, **kwargs):
		"""A layout request from outside (the scene finishing its load, a resize): rank and select again,
		then lay out. Without this a request made while the stack was loading leaves stale slots behind."""
		if self._inLayout or not self._order:
			return super().setGeometries(*args, **kwargs)
		self._inLayout = True
		try:
			self._refresh(animate=False)
		finally:
			self._inLayout = False

	def _relayoutWhenReady(self) -> None:
		if self.state_is_loading or self._inLayout or not self._order:
			return
		self.setGeometries()

	def _computeOrder(self) -> None:
		children = [g.surface for g in self.geometries.values() if isinstance(g.surface, Panel)]
		# Keep the previous rank order across a value change: Python's stable sort then keeps ties in their old order.
		known = set(children)
		order = [child for child in self._order if child in known]
		order += [child for child in children if child not in order]
		normal = [child for child in order if not self._isOther(child)]
		others = [child for child in order if self._isOther(child)]

		def key(child: Panel):
			value = self._value(child)
			if value is None:
				return (1, 0.0)
			return (0, -value if self.order == 'desc' else value)

		normal.sort(key=key)
		self._order = normal + others

	def _refresh(self, animate: bool = True) -> None:
		self._checkStale()
		if not self._stale:
			self._computeOrder()
		self._apply(animate=animate, sort=not self._stale)

	def _apply(self, animate: bool = True, sort: bool = True) -> None:
		if not self._order:
			return
		present = [child for child in self._order if not self._isOther(child) and self._present(child)]
		limit = self.limit
		selected = present[:limit] if limit is not None else present
		hidden = [child for child in present if child not in selected]
		otherRows = [child for child in self._order if self._isOther(child) and self._present(child)]
		other = otherRows[0] if otherRows else None
		showOther = other is not None and bool(hidden)
		otherValue: Optional[float] = None
		if showOther:
			valued = [child for child in hidden if self._value(child) is not None]
			if valued:
				expression = ' + '.join(f'({self._sortKey(child)})' for child in valued)
				otherValue = sum(self._value(child) for child in valued)
			else:
				expression = self._sortKey(hidden[0]) or ''
			self._setOtherExpression(other, expression)
		drawn = selected + ([other] if showOther else [])
		self._applySharedScale(selected, other if showOther else None, otherValue)
		self._show(drawn, animate=animate)

	def _bars(self, child: Panel) -> list:
		"""[Bar display] below one row. Imported here so the containers package does not import the meters."""
		from LevityDash.lib.ui.frontends.PySide.Modules.Displays.meter.bar import Bar
		found = []

		def walk(item):
			display = getattr(item, 'display', None)
			if isinstance(display, Bar):
				found.append(display)
			for grandchild in item.childItems():
				if isinstance(grandchild, Panel):
					walk(grandchild)

		walk(child)
		return found

	def _applySharedScale(self, selected: List[Panel], other: Optional[Panel], otherValue: Optional[float]) -> None:
		if self.scale != 'shared':
			return
		values = [value for child in selected if (value := self._value(child)) is not None]
		if other is not None and otherValue is not None:
			values.append(otherValue)
		if not values:
			return
		top = max(values)
		if top <= 0:
			return
		for child in [*selected, *([other] if other is not None else [])]:
			for display in self._bars(child):
				try:
					valueClass = display.valueClass
					new = valueClass(top) if isinstance(valueClass, type) else top
					if float(display.range.max) == float(new):
						continue
					display.range.max = new
					display.refresh()
				except Exception:
					log.debug('sorted-stack could not share a bar scale', exc_info=True)

	def _setOtherExpression(self, row: Panel, expression: str) -> None:
		if not expression:
			return
		if self._othersApplied.get(row) == expression:
			return
		self._othersApplied[row] = expression
		try:
			from LevityDash.lib.ui.frontends.PySide.Modules.Displays.Realtime import Realtime
		except Exception:
			return
		for panel in self._realtimes(row):
			try:
				source = getattr(panel, '_keySource', None)
				if getattr(source, 'text', None) == expression:
					continue
				panel.key = expression
			except Exception:
				log.debug('sorted-stack could not point an aggregate row at its total', exc_info=True)

	@staticmethod
	def _realtimes(item: Panel):
		if hasattr(item, '_key'):
			yield item
		for child in item.childItems():
			if isinstance(child, Panel):
				yield from SortedStack._realtimes(child)

	def _show(self, drawn: List[Panel], animate: bool = True) -> None:
		oldDrawn = set(self._drawn)
		before: Dict[Panel, float] = {}
		for child in oldDrawn:
			try:
				before[child] = child.mapToParent(QPointF(0.0, 0.0)).y()
			except RuntimeError:
				continue
		self._stopAnimations()
		for child in self._order:
			try:
				child.setTransform(QTransform())
			except RuntimeError:
				pass
		for child in self._order:
			try:
				child.setVisible(child in drawn)
			except RuntimeError:
				pass
		self._drawn = set(drawn)
		self.setVisible(bool(drawn))
		# Ranked rows already sit in rank order in `self.geometries`, so the Stack lays the drawn ones out in rank order.
		self._reorderGeometries()
		super().setGeometries()
		if self.state_is_loading:
			# The Stack refuses to lay out while its state is loading; ask again once it is safe to.
			QTimer.singleShot(0, self._relayoutWhenReady)
		if not drawn:
			return
		transition = self.transition
		onScreen = self.scene() is not None
		for child in drawn:
			try:
				newY = child.pos().y()
				if child not in oldDrawn:
					if animate and onScreen and transition > 0 and APPEAR_FADE > 0:
						self._fadeIn(child)
					continue
				delta = before.get(child, newY) - newY
				if animate and onScreen and transition > 0 and abs(delta) > 0.5:
					self._glide(child, delta, transition)
			except RuntimeError:
				continue

	def _reorderGeometries(self) -> None:
		by_surface = {g.surface: g for g in self.geometries.values()}
		reordered = {}
		for index, child in enumerate(self._order):
			geometry = by_surface.get(child)
			if geometry is not None:
				geometry.index = index
				reordered[index] = geometry
		self.geometries = reordered

	def _shown(self, geometry) -> bool:  # type: ignore[override]
		surface = geometry.surface
		if surface not in self._drawn:
			return False
		return Stack._shown(geometry)

	def _glide(self, child: Panel, delta: float, transition: float) -> None:
		animation = QVariantAnimation()
		animation.setStartValue(float(delta))
		animation.setEndValue(0.0)
		animation.setDuration(max(1, int(transition * 1000)))
		animation.setEasingCurve(QEasingCurve.Type.InOutCubic)
		animation.valueChanged.connect(lambda value, c=child: self._setOffset(c, float(value)))
		self._animations[child] = animation

		def done(c=child, a=animation):
			if self._animations.get(c) is a:
				self._animations.pop(c, None)
			try:
				c.setTransform(QTransform())
			except RuntimeError:
				pass

		animation.finished.connect(done)
		self._setOffset(child, delta)
		animation.start()

	def _fadeIn(self, child: Panel) -> None:
		base = child.opacity()
		self._fadeBase[child] = base
		animation = QVariantAnimation()
		animation.setStartValue(0.0)
		animation.setEndValue(float(base))
		animation.setDuration(max(1, int(APPEAR_FADE * 1000)))
		animation.valueChanged.connect(lambda value, c=child: self._setOpacity(c, float(value)))
		self._animations[child] = animation  # same map; a new glide replaces it and stops it

		def done(c=child, a=animation, b=base):
			if self._animations.get(c) is a:
				self._animations.pop(c, None)
			self._fadeBase.pop(c, None)
			try:
				c.setOpacity(b)
			except RuntimeError:
				pass

		animation.finished.connect(done)
		child.setOpacity(0.0)
		animation.start()

	@staticmethod
	def _setOffset(child: Panel, dy: float) -> None:
		try:
			child.setTransform(QTransform.fromTranslate(0.0, dy))
		except RuntimeError:
			pass

	@staticmethod
	def _setOpacity(child: Panel, opacity: float) -> None:
		try:
			child.setOpacity(opacity)
		except RuntimeError:
			pass

	def _stopAnimations(self) -> None:
		animations, self._animations = self._animations, {}
		for animation in animations.values():
			try:
				animation.stop()
				animation.deleteLater()
			except Exception:
				pass
		fading, self._fadeBase = self._fadeBase, {}
		for child, base in fading.items():
			try:
				child.setOpacity(base)
			except RuntimeError:
				pass
		for child in self._order:
			try:
				if child.transform() != QTransform():
					child.setTransform(QTransform())
			except RuntimeError:
				pass

	def _start(self) -> None:
		self._updateTimer()
		if self._order:
			self._refresh(animate=False)

	def _stop(self) -> None:
		self._timer.stop()
		self._stopAnimations()

	def itemChange(self, change: QGraphicsItem.GraphicsItemChange, value: Any) -> Any:
		if change == QGraphicsItem.GraphicsItemChange.ItemSceneChange and value is None:
			self._stop()
		elif change == QGraphicsItem.GraphicsItemChange.ItemSceneHasChanged and value is not None:
			QTimer.singleShot(0, self._start)
		return super().itemChange(change, value)

	def delete(self):
		self._stop()
		self._releaseBindings()
		super().delete()
