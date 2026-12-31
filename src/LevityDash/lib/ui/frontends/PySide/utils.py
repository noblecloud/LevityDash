from collections import defaultdict, namedtuple
from contextlib import contextmanager
from dataclasses import asdict, is_dataclass
from enum import Enum
from functools import cached_property, partial
from os import environ
from types import SimpleNamespace
from typing import Any, Callable, ClassVar, Dict, List, Optional, overload, Protocol, runtime_checkable, Tuple, Type, Union, Iterable

import numpy as np
from PySide6 import QtCore
from PySide6.QtCore import QLineF, QObject, QPoint, QPointF, QRectF, QSize, QSizeF, Qt, QTimer, Signal, QThread, QRect
from PySide6.QtGui import QBrush, QColor, QFont, QImage, QPainter, QPainterPath, QPen, QPixmap, QTransform, QPixmapCache, QPainterPathStroker
from PySide6.QtWidgets import (
	QApplication, QGraphicsDropShadowEffect, QGraphicsEffect, QGraphicsItem, QGraphicsPixmapItem,
	QGraphicsScene, QGraphicsSceneMouseEvent, QGraphicsPathItem
)
from yaml import Dumper, SafeDumper

from LevityDash.lib.log import debug
from LevityDash.lib.ui.frontends.PySide import itemLifetime
from LevityDash.lib.plugins.categories import CategoryItem
from LevityDash.lib.stateful import Stateful
from LevityDash.lib.ui.colors import Color
from LevityDash.lib.ui.Geometry import Geometry, Position, Size, LocationFlag
from LevityDash.lib.utils import (
	ClosestMatchEnumMeta, getItemsWithType, getItemsWithType, levenshtein, Unset,
	utilLog as log
)


def cacheItem(item: QGraphicsItem) -> None:
	"""Paint `item` to a pixmap and redraw from that until it is updated.

	For an item whose `paint()` costs real Python (a bar, a dial, a polar plot): a repaint caused by
	something else on the scene (another item animating, a graph scrolling past) then costs a pixmap blit
	instead of running its `paint()` again. `QGraphicsItem.update()` drops the pixmap, so an item that
	calls it on every change stays correct; one that paints from state it never announces would go stale.
	`DeviceCoordinateCache` keeps the pixmap at device resolution, so a scaled view stays sharp.
	`[QtOptions] itemCache = false` (or `LEVITY_ITEM_CACHE=0`) turns it off for a comparison.
	"""
	if _itemCacheOn():
		item.setCacheMode(QGraphicsItem.CacheMode.DeviceCoordinateCache)


_itemCache: Optional[bool] = None


def _itemCacheOn() -> bool:
	global _itemCache
	if _itemCache is None:
		from LevityDash.lib.config import userConfig
		_itemCache = bool(userConfig.getOrSet('QtOptions', 'itemCache', True, userConfig.getboolean))
		if (override := environ.get('LEVITY_ITEM_CACHE')) is not None:
			_itemCache = override.strip().lower() not in ('0', 'false', 'no', 'off')
	return _itemCache


@contextmanager
def painter_restore(painter: QPainter):
	painter.save()
	yield painter
	painter.restore()


def asArray(img) -> np.array:
	if isinstance(img, QPixmap):
		img = img.toImage()
	elif isinstance(img, QGraphicsPixmapItem):
		img = img.pixmap().toImage()
	incomingImage = img.convertToFormat(QImage.Format.Format_RGB32)

	width = incomingImage.width()
	height = incomingImage.height()

	ptr = incomingImage.constBits()
	arr = np.array(ptr).reshape((height, width, 4))
	return arr


def objectRepresentor(dumper, obj):
	if hasattr(obj, 'representer'):
		return obj.representer(dumper, obj)
	if hasattr(obj, '__serialize__'):
		return obj.__serialize__(dumper, obj)
	if hasattr(obj, 'toDict'):
		return dumper.represent_dict(obj.toDict())
	elif hasattr(obj, 'toJSON'):
		return dumper.represent_dict(obj.toJSON())
	elif hasattr(obj, 'state'):
		return dumper.represent_dict(obj.state.items())
	elif isinstance(obj, Enum):
		return dumper.represent_scalar(u'tag:yaml.org,2002:str', obj.name)
	if is_dataclass(obj):
		return dumper.represent_dict(asdict(obj))
	return dumper.represent_scalar(u'tag:yaml.org,2002:str', str(obj))


itemCount = 0
itemSkip = 3
INCREMENTAL_LOAD = True


def _claim(existing: list, parentItems: list, panel) -> None:
	"""Take a panel out of both the loader's candidates and the shared parent list.

	`itemLoader` owns teardown and deletes whatever is left in `parentItems`
	once every type has run, so a reused panel has to be removed from *both*
	lists. Previously each loader deleted its own leftovers from a private
	copy, which meant a type absent from the incoming file was never visited
	and its panels were never torn down at all.
	"""
	try:
		existing.remove(panel)
	except ValueError:
		pass
	try:
		parentItems.remove(panel)
	except ValueError:
		pass


def _geometry(ns) -> Optional[Geometry]:
	"""The incoming item's geometry, or None when the file omitted it.

	`geometry:` is optional in a `.levity`, but the match patterns below read
	`ns.geometry` as a value pattern - which raised AttributeError whenever it
	was missing and two or more candidates existed.
	"""
	return getattr(ns, 'geometry', None)


def _bestMatch(existing: list, geometry, tiebreak: Callable = None):
	"""The closest existing panel to an incoming item.

	Sorts by `Geometry.scoreSimilarity` - 4-D euclidean distance over
	(x, y, w, h) - with an optional per-type secondary key. With no geometry to
	compare against there is nothing meaningful to score, so the first
	remaining candidate wins rather than the call blowing up.
	"""
	if geometry is None:
		return sorted(existing, key=tiebreak)[0] if tiebreak is not None else existing[0]
	if tiebreak is None:
		return sorted(existing, key=lambda p: p.geometry.scoreSimilarity(geometry))[0]
	return sorted(existing, key=lambda p: (p.geometry.scoreSimilarity(geometry), tiebreak(p)))[0]


def _reuse(live, item) -> None:
	"""Give a live item the state its edited entry now has; one that no longer lists `items:` lets go of the children it had."""
	listed = isinstance(item, dict) and bool(item.get('items'))
	live.state = item
	if not listed and hasattr(live, 'retireListedItems'):
		live.retireListedItems()


def _named(existing: list, item) -> Optional[Any]:
	"""The one live item whose `name:` is the incoming item's, or None.

	A name is a label the author chose, so it is the best answer to "which live item is this edit of": it survives a
	move, a resize and a reorder, where geometry and position cannot tell two similar items apart. Needs exactly one
	candidate; two items sharing a name fall back to the geometry rules.
	"""
	name = item.get('name') if isinstance(item, dict) else None
	if not isinstance(name, str) or not name.strip():
		return None
	found = [i for i in existing if getattr(i, '_stateName', None) == name]
	return found[0] if len(found) == 1 else None


def loadGraphs(parent, items, parentItems, **kwargs):
	global itemCount
	GraphType = kwargs.get('type', None)
	if GraphType is not None:
		from LevityDash.lib.ui.frontends.PySide.Modules import MiniGraph as GraphType
	else:
		from LevityDash.lib.ui.frontends.PySide.Modules import GraphPanel as GraphType
	existing = [i for i in parentItems if isinstance(i, GraphType)]
	newItems = []
	while items:
		item = items.pop(0)
		if not GraphType.validate(item, context={'parent': parent}):
			log.error(f'Invalid state for graph: {item}', item)
		ns = SimpleNamespace(**item)
		geometry = _geometry(ns)
		figures = getattr(ns, 'figures', None)

		match existing:
			case [*_] if (named := _named(existing, item)) is not None:
				_claim(existing, parentItems, named)
				_reuse(named, item)
			case [graph]:
				_claim(existing, parentItems, graph)
				_reuse(graph, item)
			case [GraphType() as graph, *_] if geometry is not None and graph.geometry == geometry:
				_claim(existing, parentItems, graph)
				_reuse(graph, item)
			case []:
				item = GraphType(parent=parent, **item, cacheInitArgs=True)
				newItems.append(item)
			case [*_]:
				graph = _bestMatch(
					existing, geometry,
					tiebreak=None if figures is None else (lambda g: abs(len(figures) - len(g.figures))),
				)
				_claim(existing, parentItems, graph)
				_reuse(graph, item)

		itemCount += 1
		if INCREMENTAL_LOAD and itemCount % itemSkip == 0:
			QThread.yieldCurrentThread()
	return newItems


def loadRealtime(parent, items, parentItems, **kwargs):
	global itemCount

	from LevityDash import LevityDashboard
	from LevityDash.lib.ui.frontends.PySide.Modules import Realtime
	existing: [Realtime] = [i for i in parentItems if isinstance(i, Realtime)]
	newItems = []
	pop = getattr(type(items), 'popitem', None) or getattr(type(items), 'pop', Unset)
	while items:
		item = pop(items)
		# An expression stays text: Realtime.key registers it as a computed key.
		from LevityDash.lib.ui.frontends.PySide.Modules.Displays.Realtime import _isExpression, flattenConnection, placeConnection, placePeriod
		flattenConnection(item)
		placed = placeConnection(item, LevityDashboard.plugins)
		timed = placePeriod(item, LevityDashboard.plugins, placed[1] if placed else None)
		if not Realtime.validate(item, context={'parent': parent}):
			log.error('Invalid state for existingItem:', item)
		matchKey = None
		key = item.get('key')
		if key is None:
			# A shares bar or ring names its keys under `display.shares`; it has no single key.
			item.setdefault('title', False)
			ns = SimpleNamespace(**item)
			ns.key = None
		elif not (isinstance(key, str) and _isExpression(key)):
			item['key'] = CategoryItem(key)
			ns = SimpleNamespace(**item)
		else:
			# A panel's `key` is the computed key, so match on that, not the text.
			from LevityDash.lib.plugins.expressions import Expression
			matchKey = Expression.parse(key).key
			ns = SimpleNamespace(**item)
			ns.key = matchKey
		if matchKey is not None:
			ns.key = matchKey
		geometry = _geometry(ns)
		match existing:
			case [*_] if (named := _named(existing, item)) is not None:
				_claim(existing, parentItems, named)
				_reuse(named, item)
				if placed is not None:
					named.rememberPlace(*placed)
				if timed is not None:
					named.rememberPeriod(*timed)
			case []:
				item = Realtime(parent=parent, **item, cacheInitArgs=True)
				if placed is not None:
					item.rememberPlace(*placed)
				if timed is not None:
					item.rememberPeriod(*timed)
				newItems.append(item)
			case [existingItem]:
				_claim(existing, parentItems, existingItem)
				_reuse(existingItem, item)
				if placed is not None:
					existingItem.rememberPlace(*placed)
				if timed is not None:
					existingItem.rememberPeriod(*timed)
			case [Realtime(key=ns.key) as existingItem, *_] if geometry is not None and existingItem.geometry == geometry:
				_claim(existing, parentItems, existingItem)
				_reuse(existingItem, item)
				if placed is not None:
					existingItem.rememberPlace(*placed)
				if timed is not None:
					existingItem.rememberPeriod(*timed)
			case [*_]:
				existingItem = _bestMatch(
					existing, geometry, tiebreak=lambda g: levenshtein(str(ns.key), str(g.key))
				)
				_claim(existing, parentItems, existingItem)
				_reuse(existingItem, item)
				if placed is not None:
					existingItem.rememberPlace(*placed)
				if timed is not None:
					existingItem.rememberPeriod(*timed)
		itemCount += 1
		if INCREMENTAL_LOAD and itemCount % itemSkip == 0:
			QThread.yieldCurrentThread()
	return newItems


def loadClock(parent, items, parentItems, **kwargs):
	global itemCount

	from LevityDash.lib.ui.frontends.PySide.Modules import Clock
	existing = [i for i in parentItems if isinstance(i, Clock)]
	newItems = []
	while items:
		item = items.pop(0)
		if not Clock.validate(item):
			log.error('Invalid state for clock:', item)
		ns = SimpleNamespace(**item)
		geometry = _geometry(ns)
		format_ = getattr(ns, 'format', None)
		match existing:
			case [*_] if (named := _named(existing, item)) is not None:
				_claim(existing, parentItems, named)
				_reuse(named, item)
			case [clock]:
				_claim(existing, parentItems, clock)
				_reuse(clock, item)
			case [Clock() as clock, *_] if geometry is not None and clock.geometry == geometry:
				_claim(existing, parentItems, clock)
				_reuse(clock, item)
			case []:
				item = Clock(parent=parent, **item)
				newItems.append(item)
			case [*_]:
				clock = _bestMatch(
					existing, geometry,
					tiebreak=None if format_ is None else (lambda g: levenshtein(format_, g.format)),
				)
				_claim(existing, parentItems, clock)
				_reuse(clock, item)
		itemCount += 1
		if INCREMENTAL_LOAD and itemCount % itemSkip == 0:
			QThread.yieldCurrentThread()
	return newItems


def loadPanels(parent, items, parentItems, panelType, **kwargs) -> List[Stateful]:
	global itemCount
	Panel = panelType
	existing = [i for i in parentItems if type(i) is Panel]
	newItems = []
	while items:
		item = items.pop(0)
		if not Panel.validate(item):
			log.error('Invalid state for panel:', item)
		ns = SimpleNamespace(**item)
		geometry = _geometry(ns)
		match existing:
			case [*_] if (named := _named(existing, item)) is not None:
				_claim(existing, parentItems, named)
				_reuse(named, item)
			case [panel]:
				_claim(existing, parentItems, panel)
				_reuse(panel, item)
			case [Panel() as panel, *_] if geometry is not None and panel.geometry == geometry:
				_claim(existing, parentItems, panel)
				_reuse(panel, item)
			case []:
				item = Panel(parent=parent, **item, cacheInitArgs=True)
				newItems.append(item)
			case [*_]:
				panel = _bestMatch(existing, geometry)
				_claim(existing, parentItems, panel)
				_reuse(panel, item)
		itemCount += 1
		if INCREMENTAL_LOAD and itemCount % itemSkip == 0:
			QThread.yieldCurrentThread()
	return newItems


def loadStacks(parent, items, parentItems, valueStack, grid=False, sortedStack=False, **kwargs):
	global itemCount

	if grid:
		from LevityDash.lib.ui.frontends.PySide.Modules.Containers.Stacks import GridStack as Stack
	elif valueStack:
		from LevityDash.lib.ui.frontends.PySide.Modules.Containers import ValueStack as Stack
	elif sortedStack:
		from LevityDash.lib.ui.frontends.PySide.Modules.Containers import SortedStack as Stack
	else:
		from LevityDash.lib.ui.frontends.PySide.Modules.Containers import Stack

	existing = [i for i in parentItems if type(i) is Stack]
	newItems = []
	while items:
		item = items.pop(0)
		if not Stack.validate(item, context={'parent': parent}):
			log.error('Invalid state for stack:', item)
		ns = SimpleNamespace(**item)
		geometry = _geometry(ns)
		match existing:
			case [*_] if (named := _named(existing, item)) is not None:
				_claim(existing, parentItems, named)
				_reuse(named, item)
			case [panel]:
				_claim(existing, parentItems, panel)
				_reuse(panel, item)
			case [Stack() as panel, *_] if geometry is not None and panel.geometry == geometry:
				_claim(existing, parentItems, panel)
				_reuse(panel, item)
			case []:
				item = Stack(parent=parent, **item, cacheInitArgs=True)
				newItems.append(item)
			case [*_]:
				panel = _bestMatch(existing, geometry)
				_claim(existing, parentItems, panel)
				_reuse(panel, item)
		itemCount += 1
		if INCREMENTAL_LOAD and itemCount % itemSkip == 0:
			QThread.yieldCurrentThread()
	return newItems


def loadLabels(parent, items, parentItems, **kwargs):
	global itemCount

	from LevityDash.lib.ui.frontends.PySide.Modules import EditableLabel
	parentItems = parentItems if parentItems is not None else getattr(parent, 'items', [])
	existing = [i for i in parentItems if isinstance(i, EditableLabel)]
	newItems = []
	while items:
		item = items.pop(0)
		if not EditableLabel.validate(item):
			log.error('Invalid state for label:', item)
			continue
		ns = SimpleNamespace(**item)
		geometry = _geometry(ns)
		text = getattr(ns, 'text', None)
		match existing:
			case [*_] if (named := _named(existing, item)) is not None:
				_claim(existing, parentItems, named)
				_reuse(named, item)
			case [label]:
				_claim(existing, parentItems, label)
				_reuse(label, item)
			case [EditableLabel() as label, *_] if (
				text is not None and geometry is not None and label.text == text and label.geometry == geometry
			):
				_claim(existing, parentItems, label)
				_reuse(label, item)
			case [EditableLabel() as label, *_] if geometry is not None and label.geometry == geometry:
				_claim(existing, parentItems, label)
				_reuse(label, item)
			case [EditableLabel() as label, *_] if text is not None and label.text == text:
				_claim(existing, parentItems, label)
				_reuse(label, item)
			case []:
				item = EditableLabel(parent=parent, **item)
				newItems.append(item)
			case [*_]:
				label = _bestMatch(existing, geometry)
				_claim(existing, parentItems, label)
				_reuse(label, item)
		itemCount += 1
		if INCREMENTAL_LOAD and itemCount % itemSkip == 0:
			QThread.yieldCurrentThread()
	return newItems


def loadMoon(parent, items, parentItems, **kwargs):
	global itemCount

	from LevityDash.lib.ui.frontends.PySide.Modules import Moon
	existing = [i for i in parentItems if isinstance(i, Moon)]
	newItems = []
	while items:
		item = items.pop(0)
		ns = SimpleNamespace(**item)
		geometry = _geometry(ns)
		match existing:
			case [*_] if (named := _named(existing, item)) is not None:
				_claim(existing, parentItems, named)
				_reuse(named, item)
			case [moon]:
				_claim(existing, parentItems, moon)
				_reuse(moon, item)
			case [Moon() as moon, *_] if geometry is not None and moon.geometry == geometry:
				_claim(existing, parentItems, moon)
				_reuse(moon, item)
			case []:
				item = Moon(parent=parent, **item)
				newItems.append(item)
			case [*_]:
				moon = _bestMatch(existing, geometry)
				_claim(existing, parentItems, moon)
				_reuse(moon, item)
		itemCount += 1
		if INCREMENTAL_LOAD and itemCount % itemSkip == 0:
			QThread.yieldCurrentThread()
	return newItems


def itemLoader(parent: 'Panel', unsortedItems: list[dict], existing: list = None, **kwargs):
	"""Reconcile `unsortedItems` (raw dicts from a `.levity`) against `existing`
	(live scene items already on `parent`).

	`existing` is the single shared pool: every per-type loader below claims out
	of it via `_claim`, which removes a matched panel from both its own local
	candidate list and this shared one. Whatever is left in `existing` once every
	type has been dispatched was not claimed by anything in the incoming file -
	including a whole type that vanished entirely - and is torn down here, once,
	in one place. Previously each loader deleted its own leftovers from a
	private copy of `existing`, so a type absent from the file was never visited
	and its panels were never torn down at all.
	"""
	if not unsortedItems:
		# An empty list still retires what the file no longer lists.
		for leftover in list(existing or ()):
			itemLifetime.dispose(leftover)
		return []
	if existing is None:
		existing = []
	else:
		existing = list(existing)

	sortedItems = defaultdict(list)

	for i in unsortedItems:
		_type = i.get('type', Unset)
		if _type is Unset:
			if 'key' in i:
				_type = 'realtime.text'
			else:
				_type = 'group'
			i['type'] = _type
		if _type.startswith('disabled-') or _type.startswith('hidden-') or _type.endswith('-disabled') or _type.endswith(
			'-hidden'
		):
			continue
		_type = _type.split('.')[0]
		sortedItems[_type].append(i)

	newItems = []

	pending = list(sortedItems.items())

	for _type, group in pending:
		# One item per call, so the one that raised is known and whatever it
		# half-built can be removed without touching its siblings. One bad item
		# must not cost the dashboard: log it, put a tile where it was, go on.
		while group:
			item = group[0]
			children = set(parent.childItems())
			try:
				newItems.extend(_loadItemGroup(parent, _type, [group.pop(0)], existing, **kwargs))
			except Exception as error:
				log.error(
					f"Item failed to load and was replaced by an error tile: {_describeItem(item)} "
					f"on {_describeParent(parent)}",
					exc_info=error,
				)
				_errorTile(parent, children, item, error)

	# Whatever no loader claimed: a type that vanished from the file entirely,
	# or an item within a type that no incoming entry matched. A real delete,
	# not a hide - matches every loader's previous per-type teardown. Through
	# `dispose` so the freed item cannot be one a paint pass is still holding.
	for leftover in existing:
		itemLifetime.dispose(leftover)

	return newItems


def _errorTile(parent, childrenBefore: set, item: dict, error: Exception):
	"""Drop what the failed item half-built, then stand an ErrorTile in its place."""
	from LevityDash.lib.ui.frontends.PySide.Modules.ErrorTile import ErrorTile
	for child in parent.childItems():
		if child not in childrenBefore and child.scene() is not None:
			itemLifetime.dispose(child)
	message = (str(error).strip().splitlines() or [type(error).__name__])[0]
	label = f"{item.get('type', 'group')}" + (f" {item['key']}" if isinstance(item, dict) and isinstance(item.get('key'), str) else '')
	geometry = item.get('geometry') if isinstance(item, dict) else None
	for geometry in (geometry, None):
		try:
			ErrorTile(parent, label, f"{type(error).__name__}: {message}", geometry)
			return
		except Exception:
			for child in parent.childItems():
				if child not in childrenBefore and child.scene() is not None:
					child.scene().removeItem(child)
	log.exception("Could not build an error tile; the item is left out")


def _describeItem(item: dict) -> str:
	"""Name a raw `.levity` item the way its author would recognise it."""
	if not isinstance(item, dict):
		return repr(item)
	for field in ('key', 'name', 'title', 'text'):
		value = item.get(field, None)
		if isinstance(value, dict):
			value = value.get('text', None)
		if value:
			return f"{item.get('type', 'group')} {field}={value!r}"
	return f"{item.get('type', 'group')} (no key, name or title)"


def _describeParent(parent: 'Panel') -> str:
	for field in ('name', 'title'):
		value = getattr(parent, field, None)
		if isinstance(value, str) and value:
			return f"{type(parent).__name__}({value})"
	return type(parent).__name__


def _instrumentTypes() -> dict:
	from LevityDash.lib.ui.frontends.PySide.Modules.Displays.instruments import TYPES
	return TYPES


def _loadItemGroup(parent: 'Panel', _type: str, group: list[dict], existing: list, **kwargs) -> list:
	"""Dispatch one item type to its loader. Split out of `itemLoader` so a
	failure can be reported with the type and item that caused it."""
	match _type:
		case 'preset-error':
			# A preset use that could not be expanded (`lib/presets.py`); the caller turns the raise into an error tile.
			from LevityDash.lib.presets import PresetError
			raise PresetError(group[0].get('message', 'the preset could not be used'))
		case 'mini-graph':
			items = loadGraphs(parent, group, existing, type='mini', **kwargs)
		case 'realtime':
			items = loadRealtime(parent, group, existing, **kwargs)
		case 'clock':
			items = loadClock(parent, group, existing, **kwargs)
		case 'text' | 'label':
			items = loadLabels(parent, group, existing, **kwargs)
		case 'moon':
			items = loadMoon(parent, group, existing, **kwargs)
		case 'graph':
			items = loadGraphs(parent, group, existing, **kwargs)
		case 'value-stack' | 'stack' | 'grid' | 'sorted-stack':
			items = loadStacks(parent, group, existing, valueStack=_type == 'value-stack', grid=_type == 'grid', sortedStack=_type == 'sorted-stack', **kwargs)
		case str(panel):
			match panel:
				case 'titled-group':
					from LevityDash.lib.ui.frontends.PySide.Modules.Containers.TitleContainer import TitledPanel as Panel
				case 'switch':
					from LevityDash.lib.ui.frontends.PySide.Modules.Containers.Switch import Switch as Panel
				case 'spotlight':
					from LevityDash.lib.ui.frontends.PySide.Modules.Containers.Spotlight import Spotlight as Panel
				case 'band':
					from LevityDash.lib.ui.frontends.PySide.Modules.Containers.Band import Band as Panel
				case 'split':
					from LevityDash.lib.ui.frontends.PySide.Modules.Containers.SplitPanel import SplitPanel as Panel
				case 'polar':
					from LevityDash.lib.ui.frontends.PySide.Modules.Displays.polar.item import Polar as Panel
				case 'map':
					from LevityDash.lib.ui.frontends.PySide.Modules.Displays.weathermap.item import WeatherMap as Panel
				case 'liquid-clock':
					from LevityDash.lib.ui.frontends.PySide.Modules.Displays.liquidclock import LiquidClock as Panel
				case 'marks':
					from LevityDash.lib.ui.frontends.PySide.Modules.Displays.Marks import Marks as Panel
				case 'retro':
					from LevityDash.lib.ui.frontends.PySide.Modules.Displays.retro.item import Retro as Panel
				case 'image':
					from LevityDash.lib.ui.frontends.PySide.Modules.Displays.image.item import Image as Panel
				case 'zone-plot':
					from LevityDash.lib.ui.frontends.PySide.Modules.Displays.zoneplot.item import ZonePlot as Panel
				case 'timeline':
					from LevityDash.lib.ui.frontends.PySide.Modules.Displays.timeline.item import Timeline as Panel
				case 'ambient':
					from LevityDash.lib.ui.frontends.PySide.Modules.Displays.ambient.item import Ambient as Panel
				case 'heatmap':
					from LevityDash.lib.ui.frontends.PySide.Modules.Displays.heatmap.item import Heatmap as Panel
				case 'flow':
					from LevityDash.lib.ui.frontends.PySide.Modules.Displays.flow.item import Flow as Panel
				case name if name in _instrumentTypes():
					from LevityDash.lib.ui.frontends.PySide.Modules.Displays.instruments import itemClass
					Panel = itemClass(name)
				case _:
					from LevityDash.lib.ui.frontends.PySide.Modules import Panel
			panelType = Panel
			items = loadPanels(parent, group, existing, panelType, **kwargs)
		case _:
			log.warning(f"itemLoader: unrecognized item type {_type!r} - its dashboard items were not loaded")
			items = []
	return items


def hasState(obj):
	return 'state' in dir(obj) and hasattr(obj, 'savable') and obj.savable


def findSizePosition(*args, **kwargs):
	if 'size' in kwargs and kwargs['size'] is not None:
		pass
	elif 'width' in kwargs and 'height' in kwargs:
		width, height = kwargs['width'], kwargs['height']
		if width is not None and height is not None:
			kwargs['size'] = QSizeF(kwargs.pop('width'), kwargs.pop('height'))
	else:
		kwargs['size'] = None
	if 'position' in kwargs and kwargs['position'] is not None:
		pass
	elif 'x' in kwargs and 'y' in kwargs:
		x, y = kwargs['x'], kwargs['y']
		if x is not None and y is not None:
			kwargs['position'] = QPointF(kwargs.pop('x'), kwargs.pop('y'))
	else:
		kwargs['position'] = None

	position = getItemsWithType(args, kwargs, Position)
	size = getItemsWithType(args, kwargs, QSize, QSizeF)
	geometry = getItemsWithType(args, kwargs, Geometry)

	if kwargs['size'] is None and size:
		kwargs['size'] = size.pop(0)
	if kwargs['position'] is None and position:
		if len(position) == 2:
			kwargs['position'] = position
	if kwargs.get('geometry', None) is None and geometry:
		kwargs['geometry'] = geometry.pop(0)
	if kwargs['size'] is None:
		kwargs.pop('size')
	if kwargs['position'] is None:
		kwargs.pop('position')
	if 'geometry' in kwargs and kwargs['geometry'] is None:
		kwargs.pop('geometry')
	return kwargs


def modifyTransformValues(
	transform: QTransform,
	xTranslate: float = None,
	yTranslate: float = None,
	xScale: float = None,
	yScale: float = None,
	xRotate: float = None,
	yRotate: float = None
):
	"""Modifies the values of a QTransform inplace and also returns the modified transformation.
	All values are optional and if not specified will not be modified.

	Note: This function does not increase or decrease the transform parameters, it sets them.

	Parameters
	----------
		transform: QTransform
			The transform to modify
		xTranslate: float
			The x translation value
		yTranslate: float
			The y translation value
		xScale: float
			The x scale value
		yScale: float
			The y scale value
		xRotate: float
			The x rotation value
		yRotate: float
			The y rotation value

	Returns
	-------
		QTransform
			The modified transformation
	"""

	if xTranslate is None:
		xTranslate = transform.dx()
	if yTranslate is None:
		yTranslate = transform.dy()
	if xScale is None:
		xScale = transform.m11()
	if yScale is None:
		yScale = transform.m22()
	if xRotate is None:
		xRotate = transform.m12()
	if yRotate is None:
		yRotate = transform.m21()
	transform.setMatrix(xScale, xRotate, 0, yRotate, yScale, 0, xTranslate, yTranslate, 1)
	return transform


def estimateTextFontSize(
	font: QFont, string: str, maxWidth: Union[float, int], maxHeight: Union[float, int], resize: bool = True
) -> tuple[QRectF, QFont]:
	font = QFont(font)
	p = QPainterPath()
	p.addText(QtCore.QPoint(0, 0), font, string)
	rect = p.boundingRect()
	rect = estimateTextSize(font, string)
	while resize and (rect.width() > maxWidth or rect.width() > maxHeight):
		size = font.pixelSize()
		if font.pixelSize() < 10:
			break
		font.setPixelSize(size - 3)
		rect = estimateTextSize(font, string)
	return rect, font


def estimateTextSize(font: QFont, string: str) -> QRectF:
	p = QPainterPath()
	p.addText(QPoint(0, 0), font, string)
	return p.boundingRect()


class DisplayType(str, Enum, metaclass=ClosestMatchEnumMeta):
	Text = 'text'
	Gauge = 'gauge'
	Graph = 'graph'
	LinePlot = 'plot'
	BarPlot = 'bar'
	#: A `realtime.bar` display. Reached by name from `Realtime._init_args_` (`bar` alone is the plot above);
	#: the bar itself reports `Gauge`, so the value feed that drives a dial drives it too.
	Bar = 'meter-bar'
	ViolinPlot = 'violin'
	StripPlot = 'strip'
	AreaPlot = 'area'
	BandPlot = 'band'
	BarGraph = 'bargraph'
	WindVein = 'windVein'
	Custom = 'custom'


class GraphicsItemSignals(QObject):
	"""
	A QObject that emits signals for the GraphicsItem.
	"""
	#: Signal emitted when the item is preferredSource.
	selected = Signal()
	#: Signal emitted when the item is deselected.
	deselected = Signal()
	#: Signal emitted when the item is resized.
	resized = Signal(QRectF)
	#: Signal emitted when the item is deleted.
	deleted = Signal()
	#: Signal emitted when a child item is added.
	childAdded = Signal()
	#: Signal emitted when a child item is removed.
	childRemoved = Signal()
	#: Signal emitted when the visibility changes.
	visibility = Signal(bool)
	#: Signal emitted when the parent is changed.
	parentChanged = Signal()
	#: Signal emitted when the item is transformed.
	transformChanged = Signal(QTransform)
	#: Signal emitted when the item is clicked.
	clicked = Signal(QGraphicsSceneMouseEvent)


class mouseTimer(QTimer):
	_startPosition: QPointF
	_position: QPointF
	_timeout: Callable

	def __init__(self, timeout: Callable, interval: int = 500, singleShot: bool = True):
		self._timeout = timeout
		super(mouseTimer, self).__init__(interval=interval, timeout=self._T, singleShot=singleShot)

	def _T(self):
		self._timeout()

	def start(self, position: QPointF, *args):
		self._startPosition = position
		self._position = position
		super().start(*args)

	def updatePosition(self, position: QPointF):
		self._position = position

	def stop(self) -> None:
		self._startPosition = None
		self._position = None
		super().stop()

	@property
	def position(self):
		return self._position


class mouseHoldTimer(mouseTimer):

	def __init__(self, *args, holdArea: QRectF = None, **kwargs):
		if holdArea is None:
			holdArea = QRectF(0, 0, 10, 10)
		self._holdArea = holdArea
		super(mouseHoldTimer, self).__init__(*args, **kwargs)

	def start(self, position: QPointF):
		super(mouseHoldTimer, self).start(position)
		self._holdArea.moveCenter(self._startPosition)

	def updatePosition(self, position: QPointF):
		super(mouseHoldTimer, self).updatePosition(position)
		if not self._holdArea.contains(self._position):
			self.stop()

	def _T(self):
		if self._holdArea.contains(self._startPosition):
			super(mouseHoldTimer, self)._T()


def size_to_wh(
	size: int | float | Size | QSize | QSizeF, /,
	default: tuple[float, float] = None
) -> tuple[float, float]:
	match size:
		case float(s) | int(s):
			w = h = s
		case Size(s):
			w = float(s.width)
			h = float(s.height)
		case QSize() | QSizeF():
			w, h = (size / 2).toTuple()
		case _:
			if default is None:
				raise ValueError(f'Invalid size: {size}')
			w, h = default
	return w, h


def addCrosshair(
	painter: QPainter,
	color: QColor = Qt.red,
	size: int | float | Size | QSize | QSizeF = 2.5,
	weight=1,
	pos: QPointF = QPointF(0, 0)
):
	"""
	Adds a crosshair to the painter.
	"""
	painter.save()
	pen = QPen(color, weight)
	# pen.setCosmetic(Fa)
	painter.setPen(pen)

	x, y = size_to_wh(size, default=(2.5, 2.5))

	verticalLine = QLineF(-x, 0, x, 0)
	verticalLine.translate(pos)
	horizontalLine = QLineF(0, -y, 0, y)
	horizontalLine.translate(pos)
	painter.drawLine(verticalLine)
	painter.drawLine(horizontalLine)
	painter.restore()


def add_corner_at_point(
	painter: QPainter,
	point: QPointF,
	color: QColor = Qt.red,
	size: int | float | Size | QSize | QSizeF = 2.5,
	weight=1,
	location: LocationFlag = LocationFlag.BottomLeft,
):
	"""
	Adds a corner to the painter.
	"""

	painter.save()
	pen = QPen(color, weight)
	painter.setPen(pen)

	w, h = size_to_wh(size)

	x_origin, y_origin = x_vertical, y_vertical = x_horizontal, y_horizontal = point.toTuple()

	if location.isLeft:
		x_vertical += w
	elif location.isRight:
		x_vertical -= w
	if location.isTop:
		y_horizontal += h
	elif location.isBottom:
		y_horizontal -= h

	verticalLine = QLineF(x_origin, y_origin, x_vertical, y_vertical)
	horizontalLine = QLineF(x_origin, y_origin, x_horizontal, y_horizontal)

	painter.drawLine(verticalLine)
	painter.drawLine(horizontalLine)
	painter.restore()


def addRect(
	painter: QPainter,
	rect: QRectF,
	color: QColor = Qt.red,
	fill: QColor = Qt.transparent,
	opacity: float = None,
	offset: float | int = 0,
	width: float | int = 1,
	label_text: str = None,
	label_font: QFont = None,
):
	painter.save()

	if opacity is not None:
		painter.setOpacity(opacity)

	pen = QPen(color)
	pen.setWidth(width)
	brush = QBrush(fill or Qt.transparent)
	pen.setCosmetic(True)
	painter.setPen(pen)
	painter.setBrush(brush)
	painter.drawRect(rect.adjusted(-offset, -offset, offset, offset))
	painter.restore()

	if label_text:
		addText(painter, label_text, rect=rect)


def addText(
	painter: QPainter,
	text: str,
	/,
	color: QColor = None,
	font: QFont = None,
	font_size: int | float = 12,
	pos: QPointF = QPointF(0, 0),
	rect: QRectF = None,
	alignment: Qt.AlignmentFlag | Qt.Alignment = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop,
):
	painter.save()

	if color is None:
		color = Qt.white
		# painter.setCompositionMode(QPainter.CompositionMode_Difference)

	pen = QPen(color)
	pen.setCosmetic(True)
	pen.setBrush(color)
	painter.setPen(pen)

	font = font or QFont('monospace')
	t_scale = painter.combinedTransform().m22()

	font.setPointSizeF(font_size / (t_scale or 1))
	painter.setFont(font)

	if rect:
		painter.drawText(rect, alignment, text)
	else:
		painter.drawText(pos, text)

	painter.restore()


def addPath(
	painter: QPainter,
	path: QPainterPath,
	color: QColor | Qt.GlobalColor = Qt.red,
	fill: QColor = Qt.transparent,
	weight: float | int = 1,
	label_text: str = None,
	label_font: QFont = None,
):
	painter.save()
	pen = QPen(color)
	brush = QBrush(fill or Qt.transparent)
	pen.setWidth(weight)
	painter.setPen(pen)
	painter.setBrush(brush)
	painter.drawPath(path)
	painter.restore()

	if label_text:
		label_font = label_font or QFont()
		label_font.setPixelSize(8)
		addText(painter, label_text, rect=path.boundingRect(), font=label_font)


def addGrid(
	painter: QPainter,
	rect: QRectF,
	pen: QPen = None,
	color: QColor = None,
	opacity: float | int = None,
	weight: float | int = None,
	spacing: float | int = 10,
	label_interval: float | int = 50,
	label_font: QFont = None,
):

	painter.save()

	label_font = label_font or QFont()

	label_font.setPointSize(8)
	painter.setFont(label_font)

	pen = pen or painter.pen()

	if weight is not None:
		pen.setWidth(weight)

	color = color or pen.color()
	if opacity is not None:
		color = QColor(color)
		color.setAlpha(opacity)

	painter.setPen(pen)

	# Draw the grid lines based on pixel spacing.
	if spacing > 1 or isinstance(spacing, int):
		try:
			rect = rect.toRect()
		except AttributeError:
			pass
		x = rect.x()
		y = rect.y()
		w = rect.width()
		h = rect.height()

		for x in range(x, x + w, spacing):
			painter.drawLine(x, y, x, y + h)
			if x % label_interval == 0:
				painter.drawText(x, y + h + 10, str(x))

		for y in range(y, y + h, spacing):
			painter.drawLine(x, y, x + w, y)
			if y % label_interval == 0:
				painter.drawText(x - 30, y, str(y))

	painter.restore()

	# # Draw the grid lines based on relative spacing.
	# elif isinstance(spacing, float):
	# 	x = rect.x()
	# 	y = rect.y()
	# 	w = rect.width()
	# 	h = rect.height()
	#
	# 	for x in range(x, x + w, int(w * spacing)):
	# 		painter.drawLine(x, y, x, y + h)
	#
	# 	for y in range(y, y + h, int(h * spacing)):
	# 		painter.drawLine(x, y, x + w, y)


def path_to_QImage(
	path: QPainterPath,
	size: QSizeF,
	color: QColor = Qt.white,
	fill: QColor = Qt.transparent
) -> QImage:

	image = QImage(size.toSize(), QImage.Format.Format_ARGB32)
	image.fill(fill)
	painter = QPainter(image)
	painter.setRenderHint(QPainter.Antialiasing)
	painter.setRenderHint(QPainter.SmoothPixmapTransform)
	painter.setRenderHint(QPainter.TextAntialiasing)
	painter.setPen(QPen(color))
	painter.setBrush(QBrush(fill))
	painter.drawPath(path)
	painter.end()
	return image


def addCrosshairDecorator(func: Callable, **dkwargs) -> Callable:
	"""
	A decorator that adds a crosshair to the item.
	"""

	def wrapper(self, *args, **kwargs):
		func(self, *args, **kwargs)
		painter: QPainter = args[0] or kwargs.get('painter')
		addCrosshair(painter, **dkwargs)

	return wrapper


from PySide6.QtGui import QPalette

colorPalette = QPalette()
colorPalette.setColor(QPalette.ColorRole.Window, QColor(0, 0, 0))
colorPalette.setColor(QPalette.ColorRole.Base, QColor(0, 0, 0))

colorPalette.setColor(QPalette.ColorRole.WindowText, QColor(255, 255, 255))
colorPalette.setColor(QPalette.ColorRole.ButtonText, QColor(255, 255, 255))
colorPalette.setColor(QPalette.ColorRole.Text, QColor(255, 255, 255))



def applyThemeToPalette(palette: QPalette, active) -> QPalette:
	"""Fill the dashboard's palette from a theme. It is set on the dashboard view only, never on the QApplication."""
	R = QPalette.ColorRole
	for roles, token in (
		((R.Window, R.Base), 'background'),
		((R.WindowText, R.Text, R.ButtonText), 'text'),
		((R.Button, R.AlternateBase), 'surface'),
		((R.PlaceholderText,), 'faint'),
		((R.Mid, R.Dark), 'rule'),
		((R.Highlight,), 'accent'),
	):
		for role in roles:
			palette.setColor(role, active.color(token).QColor)
	return palette


selectionPen = QPen(QColor(colorPalette.windowText().color()), 1)
selectionPen.setDashPattern([5, 5])
debugPen = QPen(colorPalette.windowText().color(), 1)
debugPen.setCosmetic(True)

gridColor = colorPalette.windowText().color()
gridColor.setAlpha(128)
gridPen = QPen(gridColor, 1)
gridPen.setDashPattern([4, 4])

SafeDumper.add_multi_representer(object, objectRepresentor)
Dumper.add_multi_representer(object, objectRepresentor)

__all__ = ('DisplayType', 'GraphicsItemSignals', 'addCrosshair', 'estimateTextFontSize', 'estimateTextSize',
					 'findSizePosition', 'getItemsWithType', 'hasState', 'itemLoader', 'modifyTransformValues', 'mouseHoldTimer',
					 'mouseTimer', 'objectRepresentor', 'colorPalette', 'selectionPen', 'debugPen', 'gridColor', 'gridPen',
					 'RendererScene', 'DebugPaint', 'DebugPaintable', 'DebugSwitch')

useCache = False


class DebugSwitch(type(QObject)):

	def __new__(cls, name, bases, attrs):
		if '_debug_paint' in attrs and debug:
			attrs['_normal_paint'] = attrs.get('paint', None) or next(base.paint for base in bases if hasattr(base, 'paint'))
			attrs['paint'] = attrs['_debug_paint']
		return super().__new__(cls, name, bases, attrs)


@runtime_checkable
class DebugPaintable(Protocol):

	def paint(self, painter: QPainter, option, widget=None):
		...

	def _debug_paint(self, painter: QPainter, option, widget=None):
		...


@overload
def DebugPaint(enabled: bool, **kwargs): ...


def DebugPaint(cls: Type[DebugPaintable] = None, **kwargs) -> Union[Callable, Type[DebugPaintable]]:
	"""
	A class decorator that toggles the between the normal paint and the debug paint based
	on the environment variable LEVITY_DEBUG_PAINT.

	The class should have both a paint() and a _debug_paint() method.

	class Example(DebugPaintClass):

		def paint(self, painter, option, widget):
			...

		def _debug_paint(self, painter, option, widget):
			self._normal_paint(painter, option, widget)
			...

	:param cls: The class to decorate.
	:type cls: QGraphicsItem
	:return: The decorated class.
	:rtype: QGraphicsItem
	"""
	if cls is None:
		return partial(DebugPaint, **kwargs)
	elif cls is False:
		return lambda _: _
	if debug and not log.VERBOSITY - 5 or int(environ.get('LEVITY_DEBUG_PAINT', 0)):
		e = None
		try:
			cls._normal_paint = cls.paint
		except AttributeError as e:
			log.critical(f'{cls} has no paint function')
		try:
			cls.paint = cls._debug_paint
			color = kwargs.get('color', None)
			if color is not None:
				color = Color(color)
			debug_color = color or Color.random()
			cls._debug_paint_color = debug_color.QColor
			cls._debug_paint_alt_colors = debug_color.cubehelix_colors(10)
		except AttributeError as e:
			log.critical(f'{cls} has no _debug_paint function')
		if e:
			raise e
	return cls


class EffectPainter(QPainter):

	def __init__(self, *args, **kwargs):
		super(EffectPainter, self).__init__(*args, **kwargs)
		self.setRenderHint(QPainter.Antialiasing)
		self.setRenderHint(QPainter.SmoothPixmapTransform)
		self.setRenderHint(QPainter.TextAntialiasing)


def getAllParents(item: QGraphicsItem, filter: Callable[[QGraphicsItem], bool] | None = None) -> List[QGraphicsItem]:
	parents = []
	while item is not None:
		if filter is None or filter(item):
			parents.append(item)
		item = item.parentItem()
	return parents


def itemClipsChildren(item: QGraphicsItem) -> bool:
	return bool(item.flags() & QGraphicsItem.ItemClipsChildrenToShape)


class SoftShadow(QGraphicsDropShadowEffect):

	def __init__(self, owner=None, *args, **kwargs):
		super(SoftShadow, self).__init__(*args, **kwargs)
		self.owner = owner
		self.setOffset(0.0)
		if hasattr(owner, 'text'):
			self.setBlurRadius(20)
		else:
			self.setBlurRadius(60)
		self.setColor(Qt.black)


# def sourceChanged(self, flags: PySide6.QtWidgets.QGraphicsEffect.ChangeFlags) -> None:
# 	print(int(PySide6.QtWidgets.QGraphicsEffect.SourceInvalidated & flags))
# 	super().sourceChanged(flags)

# def event(self, event: QEvent) -> bool:
# 	super(SoftShadow, self).event(event)

# def update(self):
# 	if self.__owner:
# 		return
# 	super(SoftShadow, self).update()


class CachedSoftShadow(SoftShadow):
	transformAmount: ClassVar[int] = 0
	__parent__ = SoftShadow
	owner: QGraphicsPixmapItem

	def __new__(cls, *args, **kwargs):
		if not kwargs.get('useCache', useCache):
			return super(SoftShadow, cls).__new__(cls, *args, **kwargs)
		return QGraphicsDropShadowEffect.__new__(CachedSoftShadow, *args, **kwargs)

	def __init__(self, owner=None, *args, **kwargs):
		self.cache = None
		self.owner = owner
		super(CachedSoftShadow, self).__init__(owner, *args, **kwargs)

	def sourcePixmap(
		self, system: Qt.CoordinateSystem = ..., offset: Optional[QPoint] = ...,
		mode: QGraphicsDropShadowEffect.PixmapPadMode = ...
	) -> QPixmap:
		system = Qt.CoordinateSystem.LogicalCoordinates
		mode = QGraphicsDropShadowEffect.NoPad
		return super(CachedSoftShadow, self).sourcePixmap(system=system, mode=mode)

	# 	dynamic.sourcePixmap(self, system, offset, mode)
	#

	# def drawSource(self, painter: QPainter) -> None:
	# 	super(CachedSoftShadow, self).drawSource(painter)

	# def draw(self, painter):
	# 	try:
	# 		# painter.save()
	# 		# painter.resetTransform()
	# 		reload(dynamic)
	# 		# super(CachedSoftShadow, self).draw(painter)
	# 		# 		# rect = self.boundingRectFor(self.__owner.figure.boundingRect()).toRect()
	# 		# 		ownerRect = self.owner.boundingRect()
	# 		dynamic.draw(self, self.owner, painter)
	# 		# painter.restore()
	# 	except Exception as e:
	# 		pass

	#
	# 			# painter.resetTransform()
	# 			# pos = painter.transform().dx(), painter.transform().dy()
	# 			# painter.setTransform(QTransform.fromTranslate(*pos))
	# 			# rect = self.cache.rect()
	# 			# rect = painter.transform().inverted()[0].mapRect(rect)
	# 			# painter.setTransform(QTransform.fromScale(t.m11(), t.m22()))
	# 			# string = f'x: {t.dx():.5g}, y: {t.dy():.5g}, scale: {t.m11():.5g}, {t.m22():.5g}'
	# 			# painter.translate(-t.dx()/tc.m11()*painter.transform().m11() + 30, 0)
	# 			# rect = painter.worldTransform().inverted()[0].mapRect(rect)
	#
	# 			# painter.translate(-self.__owner.figure.sceneBoundingRect().x(), 0)
	# 			dynamic.paintFromCacheFunc(self, ownerRect, self.__owner, painter)
	# 		else:
	# 			# if qApp.mouseButtons():
	# 			# 	self.drawSource(painter)
	# 			# 	return
	# 			super(SoftShadow, self).draw(painter)
	# 	except Exception as e:
	# 		split = e.args[0]
	# 		message = f'{process_time():>7.5g}s: {e.__class__.__name__}: \nr{split}'
	# 		print(message)
	# 		return

	def invalidate(self):
		self.cache = None
		self.update()
		self.owner.update()


# def boundingRect(self) -> QRectF:
# 	return dynamic.boundingRect(self)


@runtime_checkable
class GeometryManager(Protocol):
	geometries: Dict[int, Geometry]

	def setGeometries(self) -> None:
		...


@runtime_checkable
class GeometryManaged(Protocol):
	geometry: Geometry
	parent: GeometryManager

	def _geometryManagerPositionChange(self, value: QPoint | QPointF) -> Tuple[bool, QPoint | QPointF]:
		...


class RendererScene(QGraphicsScene):

	def renderItem(self, item: QGraphicsItem, dispose: bool = False) -> QPixmap:
		pixel_ratio = QApplication.instance().devicePixelRatio()
		t = QTransform.fromScale(pixel_ratio, pixel_ratio)
		rect = t.mapRect(item.sceneBoundingRect())
		raster = QImage(rect.size().toSize(), QImage.Format_ARGB32)
		raster.setDevicePixelRatio(pixel_ratio)
		raster.fill(Qt.transparent)
		painter = EffectPainter(raster)
		pos = item.pos()
		painter.setBackgroundMode(Qt.TransparentMode)
		self.render(painter, rect, QRectF(QPoint(0, 0), rect.size()))
		if dispose:
			painter.end()
			self.removeItem(item)
			result = QPixmap.fromImage(raster)
			del raster
			return result
		item.setPos(pos)
		painter.end()
		result = QPixmap.fromImage(raster)
		del raster
		return result

	def bakeEffects(self, item: QGraphicsItem | QPixmap, *effects: QGraphicsEffect) -> QPixmap:
		# Convert the item to a GraphicsPixmapItem
		if not isinstance(item, QGraphicsItem):
			item = QGraphicsPixmapItem(item)

		# Add the item to the scene
		if item.scene() is not self:
			self.addItem(item)

		# Apply only the first effect and bake the pixmap
		while effects:
			effect, *effects = effects
			if isinstance(effect, type) and not issubclass(effect, QGraphicsEffect):
				log.error('Effect must be a QGraphicsEffect for baking')
				return item
			initVars = effect.__init__.__code__.co_varnames
			if 'owner' in initVars:
				effect = effect(owner=item)
			else:
				effect = effect()
			item.setGraphicsEffect(effect)
		item = self.renderItem(item, dispose=True)

		self.clear()
		return item


def rect_to_shape(rect: QRectF | QRect) -> QPainterPath:
	path = QPainterPath()
	path.addRect(rect)
	return path

QRectF.toShape = rect_to_shape
QRect.toShape = rect_to_shape


def getSceneShape(item: QGraphicsItem, path: QPainterPath = None) -> QPainterPath:
	path = path or item.shape()
	if item.scene() is None:
		raise ValueError('Item must be in a scene')
	return item.mapToScene(path)


def outline_path(
	path: QPainterPath,
	weight: float | int,
	cap_style: Qt.PenCapStyle = Qt.RoundCap,
	join_style: Qt.PenJoinStyle = Qt.RoundJoin,
	dash_pattern: Qt.PenStyle = Qt.SolidLine,
) -> QPainterPath:

	stroker = QPainterPathStroker()
	stroker.setWidth(weight)
	stroker.setCapStyle(cap_style)
	stroker.setJoinStyle(join_style)
	stroker.setDashPattern(dash_pattern)
	return stroker.createStroke(path)


class CollisionTest(QGraphicsPathItem):

	def __init__(self, *items: Iterable[QGraphicsItem|QPainterPath]):

		path = QPainterPath()

		for item in items:
			if isinstance(item, QGraphicsItem):
				path.addPath(item.mapToScene(item.shape()))
			elif isinstance(item, QPainterPath):
				path.addPath(item)
			else:
				raise TypeError(f'Invalid type {type(item)}')

		super().__init__(path)


def move_shape_into_rect(shape: QPainterPath, rect: QRectF):
	"""
	Moves the shape into the rect by translating the shape to the rect center.
	"""
	shape.translate(*(shape.boundingRect().center() - rect.center()).toTuple())


def near_point(point: QPointF, *points: Iterable[QPointF], distance: float = 10) -> bool:
	"""
	Checks if the point is near any of the points in the list.
	"""
	return any((point - p).manhattanLength() < distance for p in points)


ViewScale = namedtuple('ViewScale', 'x y')
