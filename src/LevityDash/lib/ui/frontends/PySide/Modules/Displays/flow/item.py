"""`type: flow`: nodes and the flows of power or water between them, as links with thickness and moving dots.

```yaml
- type: flow
  geometry: {x: 4%, y: 10%, width: 60%, height: 80%}
  layout: hub                  # hub | row | custom (x/y per node)
  nodes:
    - {name: solar,   key: home.solar.power,    icon: kl:sun}
    - {name: battery, key: home.battery.power,  icon: kl:battery, fill: home.battery.level}
    - {name: house,   key: home.load.power,     icon: kl:home, hub: true}
    - {name: grid,    key: home.grid.power,     icon: kl:power}
  links:
    - {from: solar,   to: house}                # amount is the `from` node's value
    - {from: battery, to: house, signed: true}  # negative flows the other way
    - {from: grid,    to: house, signed: true}
  scale: {max: 6 kW}                            # thickest link
  motion: dots                                  # dots | pulse | none
```

The item reads each node's key (and optional `fill` level) through `openCurrent`, converts every
reading into one display unit (`scale.max`'s unit, else the first reading's), and draws the links,
nodes, labels and balance into one cached picture. Dots are drawn over that picture from a single
low-frame-rate timer, which is stopped when the item is hidden, stale, or every flow is under the
motion threshold.
"""
from __future__ import annotations

import math
import time
from dataclasses import dataclass
from typing import Any, Optional

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QImage, QPainter, QPainterPath, QPen, QPolygonF
from PySide6.QtWidgets import QGraphicsItem

from LevityDash.lib.log import LevityPluginLog
from LevityDash.lib.plugins.expressions import Expression, ExpressionError, Missing
from LevityDash.lib.stateful import StateProperty
from LevityDash.lib.stopunits import measure
from LevityDash.lib.ui.colors import theme
from LevityDash.lib.ui.colors.bound import BoundColor, isBound
from LevityDash.lib.ui.follow import ValueFollower
from LevityDash.lib.ui.frontends.PySide.Modules.Panel import Panel
from LevityDash.lib.ui.frontends.PySide.Modules.condition import parseSeconds
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.polar.feed import openCurrent
from LevityDash.lib.ui.icons import getIcon, placeholderIcon
from LevityDash.lib.utils import shared
from qolkit import Unset

from .model import (
	ACTIVE_SHARE, FlowError, FlowNode, FlowLink, LinkSpec, NodeSpec, ScaleSpec, Snapshot, autoScale,
	balanceTolerance, baseSpeed, buildSnapshot, convertRaw, dotPositions, formatAge, formatNumber, formatValue,
	fractionOf, hubIndex, layoutPositions, parseDetail, parseLayout, parseMotion, parseNodes, parseLinks,
	parseScale, parseTolerance, rewriteNodeNames, unitInfo,
)

__all__ = ['Flow', 'Snapshot']

log = LevityPluginLog.getChild('Flow')

#: Frames a second for the dot animation; the timer only runs while a flow is moving.
_MOTION_INTERVAL_MS = 125
#: How often the item re-checks whether its readings have gone stale while no dots are moving.
_HOUSE_INTERVAL_MS = 30_000


class _FlowResolver:
	"""The current readings a link expression reads: node keys and any other keys it names."""

	__slots__ = ('values',)

	def __init__(self, values: dict):
		self.values = values

	def current(self, key):
		return self.values.get(str(key))

	def series(self, key, start, end):
		return None

	def at(self, key, when):
		return None

	def members(self, placed):
		return None

	def readingTime(self, key):
		return None

	def quantiles(self, key, scope, probs, when):
		return None

	def rank(self, key, scope, value, when):
		return None


@dataclass
class _Frame:
	"""Pixel geometry of one paint: node circles, link curves and the type sizes that fit them."""
	rect: QRectF
	inner: QRectF
	layout: QRectF
	unit: float
	radius: float
	centres: list
	nodeRects: list
	paths: list
	widths: list
	hairline: float
	maxWidth: float
	labelSize: float
	valueSize: float
	iconSize: float


class Flow(Panel, tag='flow'):
	"""A flow diagram: nodes around a hub, or in a row, with links whose thickness and dots show the flow."""

	__exclude__ = {..., 'items'}
	_acceptsChildren = False

	def __init__(self, *args, **kwargs):
		self._ready = False
		self._connecting = False
		self._busy = False

		# settings, parsed and raw-as-written
		self._nodesSpec: list[NodeSpec] = []
		self._nodesRaw: list = []
		self._linksSpec: list[LinkSpec] = []
		self._linksRaw: list = []
		self._nodeByName: dict[str, int] = {}
		self._layout = 'hub'
		self._motion = 'dots'
		self._detail = 'auto'
		self._scaleSpec: Optional[ScaleSpec] = None
		self._scaleRaw: Any = None
		self._toleranceSpec: Optional[tuple] = None
		self._toleranceRaw: Any = None
		self._staleRaw = '15m'
		self._staleAfter: Optional[float] = 900.0

		# feeds and the values they answer with
		self._nodeFeeds: dict = {}
		self._fillFeeds: dict = {}
		self._extraFeeds: dict = {}
		self._nodeRaw: list = []
		self._fillRaw: list = []
		self._nodeReported: list = []
		self._nodeSeen: list = []
		self._extraRaw: dict = {}
		self._exprs: list = []
		self._exprErrors: set = set()
		self._colourFollowers: list = []
		self._nodeLive: dict = {}
		self._linkLive: dict = {}

		self._snap: Optional[Snapshot] = None
		self._version = 0
		self._phase: list = []
		self._motionClock = 0.0
		self._lastMono: Optional[float] = None
		self._picture = None
		self._icons: dict = {}
		self._paintError = None
		self._timer: Optional[QTimer] = None
		self._motionTimer: Optional[QTimer] = None

		super().__init__(*args, **kwargs)
		self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemHasNoContents, False)
		self._timer = QTimer()
		self._timer.setInterval(_HOUSE_INTERVAL_MS)
		self._timer.timeout.connect(self._houseTick)
		self._timer.start()
		self._motionTimer = QTimer()
		self._motionTimer.setInterval(_MOTION_INTERVAL_MS)
		self._motionTimer.timeout.connect(self._motionTick)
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
		for timer in (getattr(self, '_timer', None), getattr(self, '_motionTimer', None)):
			if timer is not None:
				timer.stop()
		self._closeFeeds()
		self._closeColours()
		self._picture = None

	def delete(self):
		self.release()
		super().delete()

	def itemChange(self, change, value):
		if change == QGraphicsItem.GraphicsItemChange.ItemVisibleHasChanged:
			self._updateMotion()
		return super().itemChange(change, value)

	def _resized(self, *_):
		if getattr(self, '_ready', False):
			self._picture = None
			self.update()

	def _themeChanged(self, *_):
		if getattr(self, '_ready', False):
			self._version += 1
			self.update()

	def _houseTick(self):
		if not getattr(self, '_ready', False):
			return
		if self.scene() is None or not self.isVisible():
			self._updateMotion()
			return
		self._refreshStale()
		self._updateMotion()

	# -- feeds ------------------------------------------------------------------------------

	def _closeFeeds(self):
		seen = set()
		for group in (self._nodeFeeds, self._fillFeeds, self._extraFeeds):
			for feed in list(group.values()):
				if id(feed) in seen:
					continue
				seen.add(id(feed))
				try:
					feed.close()
				except Exception:  # noqa: BLE001
					pass
			group.clear()
		self._extraRaw.clear()
		self._exprs = []

	def _open(self, key: str, callback):
		feed = openCurrent(key, callback)
		try:
			value = feed.get()
		except Exception:  # noqa: BLE001 - a feed without get() starts on its first callback
			value = Unset
		if value is not Unset:
			callback(None if value is None else value)
		return feed

	def _nodeChanged(self, index: int, value):
		if not getattr(self, '_ready', False):
			return
		value = None if value is Unset else value
		while len(self._nodeRaw) <= index:
			self._nodeRaw.append(None)
			self._nodeReported.append(False)
			self._nodeSeen.append(None)
		self._nodeRaw[index] = value
		self._nodeReported[index] = True
		if value is not None:
			self._nodeSeen[index] = shared.now()
		self._feedChanged()

	def _fillChanged(self, index: int, value):
		if not getattr(self, '_ready', False):
			return
		value = None if value is Unset else value
		while len(self._fillRaw) <= index:
			self._fillRaw.append(None)
		self._fillRaw[index] = value
		self._feedChanged()

	def _extraChanged(self, key: str, value):
		if not getattr(self, '_ready', False):
			return
		self._extraRaw[key] = None if value is Unset else value
		self._feedChanged()

	def _feedChanged(self):
		if not getattr(self, '_ready', False) or self._connecting:
			return
		self._recompute()
		self._updateMotion()
		self.update()

	def _settingsChanged(self, *_):
		if not getattr(self, '_ready', False):
			return
		self._connect()

	def _dataChanged(self, *_):
		if not getattr(self, '_ready', False):
			return
		self._recompute()
		self._updateMotion()
		self.update()

	def _viewChanged(self, *_):
		if not getattr(self, '_ready', False):
			return
		self._version += 1
		self.update()

	def _motionChanged(self, *_):
		if not getattr(self, '_ready', False):
			return
		self._updateMotion()
		self.update()

	def refresh(self):
		"""Re-open the feeds and read the settings again (after a test changes data or a setting)."""
		if getattr(self, '_ready', False):
			self._connect()

	def _connect(self):
		if not getattr(self, '_ready', False):
			return
		self._connecting = True
		try:
			self._closeFeeds()
			nodes = self._nodesSpec
			links = self._linksSpec
			self._nodeByName = {node.name: i for i, node in enumerate(nodes)}
			count = len(nodes)
			self._nodeRaw = [None] * count
			self._nodeReported = [False] * count
			self._nodeSeen = [None] * count
			self._fillRaw = [None] * count
			self._exprErrors.clear()
			for i, node in enumerate(nodes):
				if node.key:
					try:
						self._nodeFeeds[i] = self._open(node.key, lambda value, i=i: self._nodeChanged(i, value))
					except Exception as error:  # noqa: BLE001 - a bad key must not take the dashboard down
						log.warning(f'flow node {node.name!r} key {node.key!r}: {error!r}; it stays hollow')
				if node.fill:
					try:
						self._fillFeeds[i] = self._open(node.fill, lambda value, i=i: self._fillChanged(i, value))
					except Exception as error:  # noqa: BLE001
						log.warning(f'flow node {node.name!r} fill {node.fill!r}: {error!r}')
			self._exprs = [None] * len(links)
			node_keys = {node.key for node in nodes if node.key}
			for index, link in enumerate(links):
				if not isinstance(link.amount, str) or link.amount in self._nodeByName:
					continue
				try:
					expression = Expression.parse(rewriteNodeNames(link.amount, nodes))
				except (ExpressionError, FlowError) as error:
					log.warning(f'flow link {index + 1} amount {link.amount!r}: {error}; it draws no flow')
					continue
				self._exprs[index] = expression
				for key in expression.inputKeys:
					text = str(key)
					if text in node_keys or text in self._extraFeeds:
						continue
					try:
						self._extraFeeds[text] = self._open(text, lambda value, k=text: self._extraChanged(k, value))
					except Exception as error:  # noqa: BLE001
						log.warning(f'flow link amount key {text!r}: {error!r}')
			self._buildColours()
		finally:
			self._connecting = False
		self._recompute()
		self._updateMotion()
		self.update()

	def _buildColours(self):
		self._closeColours()
		self._nodeLive = {}
		self._linkLive = {}
		for index, node in enumerate(self._nodesSpec):
			spec = node.color
			if not isBound(spec):
				continue
			try:
				bound = BoundColor(spec)
				follower = ValueFollower(bound, lambda colour, i=index: self._boundColour('node', i, colour), 'flow node colour')
			except Exception as error:  # noqa: BLE001 - a bad colour must not take the board down
				log.warning(f'flow node {node.name!r} colour {spec!r}: {error}; it keeps the node default')
				continue
			self._colourFollowers.append(follower)
		for index, link in enumerate(self._linksSpec):
			spec = link.color
			if not isBound(spec):
				continue
			try:
				bound = BoundColor(spec)
				follower = ValueFollower(bound, lambda colour, i=index: self._boundColour('link', i, colour), 'flow link colour')
			except Exception as error:  # noqa: BLE001
				log.warning(f'flow link {index + 1} colour {spec!r}: {error}; it keeps the node colour')
				continue
			self._colourFollowers.append(follower)

	def _closeColours(self):
		for follower in getattr(self, '_colourFollowers', ()):
			try:
				follower.close()
			except Exception:  # noqa: BLE001
				pass
		self._colourFollowers = []
		self._nodeLive = {}
		self._linkLive = {}

	def _boundColour(self, kind: str, index: int, colour):
		try:
			qcolour = QColor(colour.QColor)
		except Exception:  # noqa: BLE001
			return
		if kind == 'node':
			self._nodeLive[index] = qcolour
		else:
			self._linkLive[index] = qcolour
		if getattr(self, '_ready', False):
			self.update()

	# -- data -------------------------------------------------------------------------------

	def _staleState(self) -> tuple[bool, float]:
		if not self._staleAfter:
			return False, 0.0
		seen = [stamp for raw, stamp in zip(self._nodeRaw, self._nodeSeen) if raw is not None]
		if not seen:
			return False, 0.0
		stamps = [stamp for stamp in seen if stamp is not None]
		if len(stamps) < len(seen):
			return False, 0.0  # a valued node with no timestamp is being read for the first time
		newest = max(stamps)
		try:
			age = max(0.0, (shared.now() - newest).total_seconds())
		except Exception:  # noqa: BLE001
			return False, 0.0
		if age >= self._staleAfter:
			return True, age
		return False, 0.0

	def _refreshStale(self):
		snap = self._snap
		if snap is None:
			return
		stale, _age = self._staleState()
		if stale != snap.stale:
			self._recompute()
			self._updateMotion()
			self.update()

	def _resolverValues(self) -> dict:
		values: dict = {}
		for index, node in enumerate(self._nodesSpec):
			if not node.key or index >= len(self._nodeRaw):
				continue
			values.setdefault(node.key, self._nodeRaw[index])
		values.update(self._extraRaw)
		return values

	def _resolveAmount(self, index: int):
		if index >= len(self._linksSpec):
			return None
		link = self._linksSpec[index]
		if link.amount is None:
			node = self._nodeByName.get(link.fromName)
			return self._nodeRaw[node] if node is not None and node < len(self._nodeRaw) else None
		if isinstance(link.amount, (int, float)) and not isinstance(link.amount, bool):
			return float(link.amount)
		text = link.amount
		node = self._nodeByName.get(text)
		if node is not None:
			return self._nodeRaw[node] if node < len(self._nodeRaw) else None
		expression = self._exprs[index] if index < len(self._exprs) else None
		if expression is None:
			return None
		try:
			value = expression.evaluate(_FlowResolver(self._resolverValues()), now=shared.now())
		except Exception as error:  # noqa: BLE001 - a bad reading must not take the dashboard down
			mark = (index, repr(error))
			if mark not in self._exprErrors:
				self._exprErrors.add(mark)
				log.warning(f'flow link {text!r}: {error!r}; it draws no flow')
			return None
		if value is Missing or value is None:
			return None
		return value

	def _toleranceDisplay(self, display) -> Optional[float]:
		if self._toleranceSpec is None:
			return None
		number, unit = self._toleranceSpec
		if not unit:
			return float(number)
		try:
			converted = convertRaw(measure(number, unit), display)
		except Exception:  # noqa: BLE001
			return float(number)
		return float(number) if converted is None else converted

	def _buildSnapshot(self) -> Snapshot:
		nodes = self._nodesSpec
		links = self._linksSpec
		raws = [self._nodeRaw[i] if i < len(self._nodeRaw) else None for i in range(len(nodes))]
		display = unitInfo(raws, self._scaleSpec)
		values = [convertRaw(raw, display) for raw in raws]
		fills = [
			fractionOf(self._fillRaw[i]) if node.fill and i < len(self._fillRaw) else None
			for i, node in enumerate(nodes)
		]
		positions = layoutPositions(nodes, self._layout)
		hub = hubIndex(nodes, self._layout)
		amounts = [convertRaw(self._resolveAmount(i), display) for i in range(len(links))]
		if self._scaleSpec is not None:
			scale_max = float(self._scaleSpec.maximum)
		else:
			scale_max = autoScale(amounts)
		tolerance = balanceTolerance(scale_max, self._toleranceDisplay(display))
		stale, stale_age = self._staleState()
		loaded = any(value is not None for value in values)
		reported = any(self._nodeReported) if self._nodeReported else False
		return buildSnapshot(
			nodes, positions, values, fills, links, amounts, raws,
			hub=hub, unit=display.symbol, scaleMax=scale_max, tolerance=tolerance,
			stale=stale, staleAge=stale_age, loaded=loaded, reported=reported,
		)

	def _recompute(self):
		if not getattr(self, '_ready', False) or getattr(self, '_busy', False):
			return
		self._busy = True
		try:
			snap = self._buildSnapshot()
			self._snap = snap
			self._version += 1
			if len(self._phase) != len(snap.links):
				phases = list(self._phase[:len(snap.links)])
				phases.extend([0.0] * (len(snap.links) - len(phases)))
				self._phase = phases
		except Exception as error:  # noqa: BLE001 - a bad reading must not take the dashboard down
			log.warning(f'flow could not read its data: {error!r}', exc_info=True)
		finally:
			self._busy = False

	def snapshot(self) -> Snapshot:
		if self._snap is None:
			self._recompute()
		return self._snap or Snapshot()

	# -- motion -----------------------------------------------------------------------------

	def _upClose(self) -> bool:
		if self._detail == 'close':
			return True
		if self._detail == 'room':
			return False
		return self._densityName() != 'room'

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

	def _motionWanted(self, snap: Optional[Snapshot] = None) -> bool:
		if not getattr(self, '_ready', False):
			return False
		if self._motion == 'none':
			return False
		snap = snap if snap is not None else self._snap
		if snap is None or snap.stale or snap.placeholder or not snap.loaded:
			return False
		if self.scene() is None or not self.isVisible():
			return False
		return any(link.active for link in snap.links)

	def _updateMotion(self):
		timer = getattr(self, '_motionTimer', None)
		if timer is None:
			return
		wanted = self._motionWanted()
		if wanted and not timer.isActive():
			self._lastMono = time.monotonic()
			timer.start()
		elif not wanted and timer.isActive():
			timer.stop()

	def _motionTick(self):
		timer = self._motionTimer
		if not getattr(self, '_ready', False) or timer is None:
			return
		snap = self._snap
		if snap is None or not self._motionWanted(snap):
			timer.stop()
			return
		now = time.monotonic()
		last = self._lastMono if self._lastMono is not None else now
		dt = max(0.0, min(0.5, now - last))
		self._lastMono = now
		self._refreshStale()
		snap = self._snap or snap
		if not self._motionWanted(snap):
			timer.stop()
			self.update()
			return
		speed = baseSpeed(not self._upClose())
		for index, link in enumerate(snap.links):
			if not link.active or link.amount is None:
				continue
			share = link.amount / snap.scaleMax if snap.scaleMax else 0.0
			share = max(-1.0, min(1.0, share))
			if index >= len(self._phase):
				self._phase.extend([0.0] * (index + 1 - len(self._phase)))
			self._phase[index] = (self._phase[index] + share * speed * dt) % 1.0
		self._motionClock += dt
		self.update()

	# -- painting ---------------------------------------------------------------------------

	@staticmethod
	def _token(active, name: str) -> QColor:
		for candidate in (name, 'accent', 'text'):
			try:
				return QColor(active.color(candidate).QColor)
			except Exception:  # noqa: BLE001
				continue
		return QColor('#ffffff')

	@staticmethod
	def _font(active, role: str, px: float, weight=QFont.Weight.Normal) -> QFont:
		font = QFont(active.font(role))
		font.setPixelSize(int(max(6, round(px))))
		font.setWeight(weight)
		return font

	def _colour(self, active, raw, fallback: str = 'accent') -> QColor:
		try:
			if hasattr(raw, 'QColor'):
				return QColor(raw.QColor)
			text = str(raw or '').strip()
			if text.startswith('$') and len(text) > 1:
				return self._token(active, text[1:])
			if text:
				colour = QColor(text)
				if colour.isValid():
					return colour
		except Exception:  # noqa: BLE001
			pass
		return self._token(active, fallback)

	def _nodeColour(self, active, node: FlowNode) -> QColor:
		live = self._nodeLive.get(node.index)
		if live is not None:
			return QColor(live)
		spec = node.color
		if spec is None:
			if node.hub:
				return self._token(active, 'accent')
			# The series palette in order, skipping a series that is the accent's own colour so
			# the hub does not share its hue with a neighbour (dusk's series-2 is its accent).
			accent = self._token(active, 'accent')
			for step in range(6):
				token = f'series-{((node.index + step) % 6) + 1}'
				colour = self._token(active, token)
				if colour != accent:
					return colour
			return accent
		if isBound(spec):
			try:
				bound = BoundColor(spec)
				colour = bound.colorFor(node.raw) if node.raw is not None else None
				if colour is None and bound.fallback is not None:
					colour = bound.fallback
				if colour is not None:
					return QColor(colour.QColor)
			except Exception:  # noqa: BLE001
				pass
			return self._token(active, 'muted')
		return self._colour(active, spec, 'accent')

	def _linkColour(self, active, link: FlowLink, nodeColours: list) -> QColor:
		live = self._linkLive.get(link.index)
		if live is not None:
			return QColor(live)
		spec = link.color
		if spec is None:
			return QColor(nodeColours[link.fromIndex]) if link.fromIndex < len(nodeColours) else self._token(active, 'accent')
		if isBound(spec):
			try:
				bound = BoundColor(spec)
				if bound.fallback is not None:
					return QColor(bound.fallback.QColor)
			except Exception:  # noqa: BLE001
				pass
			return self._token(active, 'muted')
		return self._colour(active, spec, 'accent')

	def _iconFor(self, name: str):
		if name in self._icons:
			return self._icons[name]
		try:
			icon = getIcon(name)
		except Exception as error:  # noqa: BLE001 - a missing glyph falls back to the node's initial
			log.warning(f'flow: icon {name!r} could not be read: {error!r}')
			icon = None
		self._icons[name] = icon
		return icon

	def _buildFrame(self, rect: QRectF, snap: Snapshot, close: bool) -> _Frame:
		unit = max(1.0, min(rect.width(), rect.height()))
		pad = unit * 0.03
		inner = rect.adjusted(pad, pad, -pad, -pad)
		reserve = unit * (0.115 if close else 0.075)
		layout = QRectF(inner.left(), inner.top(), max(1.0, inner.width()), max(1.0, inner.height() - reserve))
		base = max(1.0, min(layout.width(), layout.height()))
		radius = base * 0.125
		hairline = max(1.2, unit * 0.0026)
		max_width = max(hairline * 2.5, unit * 0.050)
		centres: list[QPointF] = []
		node_rects: list[QRectF] = []
		for node in snap.nodes:
			cx = layout.left() + node.cx * layout.width()
			cy = layout.top() + node.cy * layout.height()
			centres.append(QPointF(cx, cy))
			node_rects.append(QRectF(cx - radius, cy - radius, 2.0 * radius, 2.0 * radius))
		paths: list[QPainterPath] = []
		widths: list[float] = []
		for link in snap.links:
			from_index, to_index = link.fromIndex, link.toIndex
			path = QPainterPath()
			if 0 <= from_index < len(centres) and 0 <= to_index < len(centres):
				p0, p1 = centres[from_index], centres[to_index]
				dx, dy = p1.x() - p0.x(), p1.y() - p0.y()
				dist = math.hypot(dx, dy)
				gap = radius * 1.04
				if dist > 2.0 * gap:
					ux, uy = dx / dist, dy / dist
					sx, sy = p0.x() + ux * gap, p0.y() + uy * gap
					ex, ey = p1.x() - ux * gap, p1.y() - uy * gap
					dx, dy = ex - sx, ey - sy
					if abs(dx) >= abs(dy):
						c1x, c1y = sx + dx * 0.45, sy
						c2x, c2y = ex - dx * 0.45, ey
					else:
						c1x, c1y = sx, sy + dy * 0.45
						c2x, c2y = ex, ey - dy * 0.45
					path.moveTo(sx, sy)
					path.cubicTo(c1x, c1y, c2x, c2y, ex, ey)
			paths.append(path)
			if link.share is None or link.magnitude is None or link.magnitude <= 0:
				widths.append(hairline)
			else:
				widths.append(hairline + (max_width - hairline) * max(0.0, min(1.0, link.share)))
		return _Frame(
			rect=rect, inner=inner, layout=layout, unit=unit, radius=radius, centres=centres,
			nodeRects=node_rects, paths=paths, widths=widths, hairline=hairline, maxWidth=max_width,
			labelSize=radius * (0.40 if close else 0.44), valueSize=radius * (0.36 if close else 0.0),
			iconSize=radius * (1.00 if close else 1.22),
		)

	def _paintInto(self, painter: QPainter, rect: QRectF, snap: Snapshot, scale: float):
		active = theme.active()
		close = self._upClose()
		node_colours = [self._nodeColour(active, node) for node in snap.nodes]
		frame = self._buildFrame(rect, snap, close)
		key = (
			round(rect.x(), 2), round(rect.y(), 2), round(rect.width(), 2), round(rect.height(), 2),
			round(scale, 3), self._version, close,
		)
		if self._picture is None or self._picture[0] != key:
			self._picture = (key, self._renderStatic(frame, snap, active, close, scale, node_colours))
		painter.drawImage(rect, self._picture[1])
		self._paintDots(painter, frame, snap, active, close, node_colours)

	def _renderStatic(self, frame: _Frame, snap: Snapshot, active, close: bool, scale: float, nodeColours: list):
		rect = frame.rect
		width = max(1, int(math.ceil(rect.width() * scale)))
		height = max(1, int(math.ceil(rect.height() * scale)))
		image = QImage(width, height, QImage.Format.Format_ARGB32_Premultiplied)
		image.fill(Qt.GlobalColor.transparent)
		painter = QPainter(image)
		painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
		painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
		painter.scale(scale, scale)
		painter.translate(-rect.left(), -rect.top())
		try:
			self._drawStatic(painter, frame, snap, active, close, nodeColours)
		finally:
			painter.end()
		return image

	def _drawStatic(self, painter: QPainter, frame: _Frame, snap: Snapshot, active, close: bool, nodeColours: list):
		for link in snap.links:
			colour = self._linkColour(active, link, nodeColours)
			self._drawLink(painter, frame, link, colour)
		if close:
			for link in snap.links:
				if link.active:
					self._drawArrow(painter, frame, link, self._linkColour(active, link, nodeColours))
		for node in snap.nodes:
			self._drawNode(painter, frame, node, nodeColours[node.index], active, close, snap.stale)
			self._drawNodeText(painter, frame, node, active, close, snap.stale, snap.unit)
		self._drawBalance(painter, frame, snap, active, close)
		if snap.stale and close:
			self._drawStale(painter, frame, snap, active)

	def _drawLink(self, painter: QPainter, frame: _Frame, link: FlowLink, colour: QColor):
		path = frame.paths[link.index]
		if path.isEmpty():
			return
		width = frame.widths[link.index]
		if link.dashed or link.magnitude is None or link.magnitude <= 0:
			pen_colour = QColor(colour)
			pen_colour.setAlphaF(0.55 if link.dashed else 0.52)
			pen = QPen(pen_colour, max(frame.hairline, min(width, frame.maxWidth * 0.4)))
			if link.dashed:
				pen.setStyle(Qt.PenStyle.CustomDashLine)
				pen.setDashPattern([3.0, 2.4])
				pen.setCapStyle(Qt.PenCapStyle.FlatCap)
			else:
				pen.setCapStyle(Qt.PenCapStyle.RoundCap)
			painter.setPen(pen)
			painter.setBrush(Qt.BrushStyle.NoBrush)
			painter.drawPath(path)
			return
		base = QColor(colour)
		base.setAlphaF(0.26)
		pen = QPen(base, width, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
		painter.setPen(pen)
		painter.setBrush(Qt.BrushStyle.NoBrush)
		painter.drawPath(path)
		core = QColor(colour)
		core.setAlphaF(0.50)
		core_pen = QPen(core, max(1.0, width * 0.24), Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
		painter.setPen(core_pen)
		painter.drawPath(path)

	def _drawArrow(self, painter: QPainter, frame: _Frame, link: FlowLink, colour: QColor):
		path = frame.paths[link.index]
		if path.isEmpty():
			return
		reversed_ = link.source != link.fromIndex
		t = 0.10 if reversed_ else 0.90
		point = path.pointAtPercent(t)
		before = path.pointAtPercent(max(0.0, t - 0.02))
		after = path.pointAtPercent(min(1.0, t + 0.02))
		dx, dy = (before.x() - after.x(), before.y() - after.y()) if reversed_ else (after.x() - before.x(), after.y() - before.y())
		length = math.hypot(dx, dy)
		if length <= 1e-6:
			return
		dx, dy = dx / length, dy / length
		size = max(4.0, frame.radius * 0.21)
		tip = QPointF(point.x() + dx * size * 0.8, point.y() + dy * size * 0.8)
		back_x, back_y = point.x() - dx * size * 0.45, point.y() - dy * size * 0.45
		px, py = -dy, dx
		left = QPointF(back_x + px * size * 0.55, back_y + py * size * 0.55)
		right = QPointF(back_x - px * size * 0.55, back_y - py * size * 0.55)
		arrow = QColor(colour)
		arrow.setAlphaF(0.92)
		painter.setPen(Qt.PenStyle.NoPen)
		painter.setBrush(arrow)
		painter.drawPolygon(QPolygonF([tip, left, right]))

	def _drawNode(self, painter: QPainter, frame: _Frame, node: FlowNode, colour: QColor, active, close: bool, stale: bool):
		rect = frame.nodeRects[node.index]
		r = frame.radius
		muted = self._token(active, 'muted')
		if node.missing:
			ring = QColor(muted)
			ring.setAlphaF(0.55)
			painter.setBrush(Qt.BrushStyle.NoBrush)
			painter.setPen(QPen(ring, max(1.2, r * 0.05)))
			painter.drawEllipse(rect)
		else:
			fade = 0.62 if stale else 1.0
			fill = QColor(colour)
			fill.setAlphaF(0.15 * fade)
			painter.setPen(Qt.PenStyle.NoPen)
			painter.setBrush(fill)
			painter.drawEllipse(rect)
			if close and node.fill is not None:
				painter.save()
				clip = QPainterPath()
				clip.addEllipse(rect)
				painter.setClipPath(clip)
				level = max(0.0, min(1.0, node.fill))
				bar = QColor(colour)
				bar.setAlphaF(0.38 * fade)
				painter.setPen(Qt.PenStyle.NoPen)
				painter.setBrush(bar)
				height = rect.height() * level
				painter.drawRect(QRectF(rect.left(), rect.bottom() - height, rect.width(), height))
				painter.restore()
			ring = QColor(colour)
			ring.setAlphaF(0.95 if not stale else 0.55)
			painter.setPen(QPen(ring, max(1.5, r * 0.07)))
			painter.setBrush(Qt.BrushStyle.NoBrush)
			painter.drawEllipse(rect)
		has_fill = (not node.missing) and close and node.fill is not None
		icon_size = frame.iconSize * (0.86 if has_fill else 1.0)
		centre = rect.center()
		if has_fill:
			centre = QPointF(centre.x(), centre.y() - r * 0.10)
		icon_colour = QColor(muted if node.missing else colour)
		icon_colour.setAlphaF(0.50 if node.missing else (0.62 if stale else 1.0))
		self._drawNodeIcon(painter, node, centre, icon_size, icon_colour, active)
		if has_fill:
			text = f'{formatNumber(round(node.fill * 100))}%'
			colour_text = self._token(active, 'text')
			colour_text.setAlphaF(0.60 if stale else 0.92)
			self._drawCentred(painter, self._font(active, 'body', r * 0.30, QFont.Weight.Medium), colour_text,
			                  rect.center().x(), rect.bottom() - r * 0.20, text)

	def _drawNodeIcon(self, painter: QPainter, node: FlowNode, centre: QPointF, size: float, colour: QColor, active):
		if node.icon:
			icon = self._iconFor(node.icon)
			if icon is not None:
				if getattr(icon, 'isVector', False):
					path = icon.painterPath(size)
					bounds = path.boundingRect()
					painter.save()
					painter.translate(centre.x() - bounds.center().x(), centre.y() - bounds.center().y())
					painter.fillPath(path, colour)
					painter.restore()
					return
				font = QFont(icon.font)
				font.setPixelSize(int(max(8, round(size))))
				painter.setFont(font)
				painter.setPen(colour)
				metrics = QFontMetricsF(font)
				text = str(icon)
				painter.drawText(QPointF(centre.x() - metrics.horizontalAdvance(text) / 2, centre.y() + metrics.ascent() / 2 - metrics.descent() / 2), text)
				return
		# No icon (or an unknown one): the first letter of the node's label.
		letter = (node.label or node.name or '?')[:1].upper()
		font = self._font(active, 'display', size * 0.80, QFont.Weight.DemiBold)
		metrics = QFontMetricsF(font)
		painter.setFont(font)
		painter.setPen(colour)
		painter.drawText(QPointF(centre.x() - metrics.horizontalAdvance(letter) / 2, centre.y() + metrics.ascent() / 2 - metrics.descent() / 2), letter)

	def _drawCentred(self, painter: QPainter, font: QFont, colour: QColor, cx: float, baseline: float, text: str):
		metrics = QFontMetricsF(font)
		painter.setFont(font)
		painter.setPen(colour)
		painter.drawText(QPointF(cx - metrics.horizontalAdvance(text) / 2, baseline), text)

	def _drawNodeText(self, painter: QPainter, frame: _Frame, node: FlowNode, active, close: bool, stale: bool, unit: str):
		rect = frame.nodeRects[node.index]
		r = frame.radius
		muted = self._token(active, 'muted')
		text_colour = self._token(active, 'text')
		label_font = self._font(active, 'body', frame.labelSize, QFont.Weight.DemiBold)
		label_metrics = QFontMetricsF(label_font)
		available = max(8.0, rect.width() * 2.1)
		elided = label_metrics.elidedText(node.label, Qt.TextElideMode.ElideRight, available)
		label_baseline = rect.bottom() + label_metrics.ascent() + r * 0.10
		label_colour = QColor(muted if node.missing else text_colour)
		label_colour.setAlphaF(0.75 if node.missing else (0.55 if stale else 0.92))
		painter.setFont(label_font)
		painter.setPen(label_colour)
		painter.drawText(QPointF(rect.center().x() - label_metrics.horizontalAdvance(elided) / 2, label_baseline), elided)
		if not close:
			return
		value_font = self._font(active, 'body', frame.valueSize, QFont.Weight.Medium)
		value_metrics = QFontMetricsF(value_font)
		if node.missing:
			value_text = '—'
			value_colour = QColor(muted)
			value_colour.setAlphaF(0.75)
		else:
			value_text = formatValue(node.value, unit)
			value_colour = QColor(text_colour)
			value_colour.setAlphaF(0.55 if stale else 0.95)
		value_baseline = label_baseline + label_metrics.descent() + value_metrics.ascent() + r * 0.02
		painter.setFont(value_font)
		painter.setPen(value_colour)
		painter.drawText(QPointF(rect.center().x() - value_metrics.horizontalAdvance(value_text) / 2, value_baseline), value_text)

	def _drawBalance(self, painter: QPainter, frame: _Frame, snap: Snapshot, active, close: bool):
		if snap.hub is None or snap.hub >= len(frame.nodeRects):
			return
		rect = frame.nodeRects[snap.hub]
		r = frame.radius
		warn_colour = self._token(active, 'warn')
		muted = self._token(active, 'muted')
		if snap.balanceWarn:
			badge = max(7.0, r * 0.24)
			centre = QPointF(rect.center().x() + r * 0.74, rect.center().y() - r * 0.74)
			painter.setPen(Qt.PenStyle.NoPen)
			painter.setBrush(warn_colour)
			painter.drawEllipse(centre, badge, badge)
			font = self._font(active, 'body', badge * 1.5, QFont.Weight.Bold)
			metrics = QFontMetricsF(font)
			painter.setFont(font)
			painter.setPen(self._token(active, 'background'))
			painter.drawText(
				QPointF(centre.x() - metrics.horizontalAdvance('?') / 2, centre.y() + metrics.ascent() / 2 - metrics.descent() / 2),
				'?',
			)
		if not close or snap.net is None:
			return
		label_metrics = QFontMetricsF(self._font(active, 'body', frame.labelSize, QFont.Weight.DemiBold))
		value_metrics = QFontMetricsF(self._font(active, 'body', frame.valueSize, QFont.Weight.Medium))
		label_baseline = rect.bottom() + label_metrics.ascent() + r * 0.10
		value_baseline = label_baseline + label_metrics.descent() + value_metrics.ascent() + r * 0.02
		text = f'in {formatValue(snap.net, snap.unit)}'
		font = self._font(active, 'body', frame.valueSize * 0.9, QFont.Weight.Medium)
		metrics = QFontMetricsF(font)
		colour = QColor(warn_colour if snap.balanceWarn else muted)
		colour.setAlphaF(0.60 if snap.stale else 0.90)
		painter.setFont(font)
		painter.setPen(colour)
		baseline = value_baseline + metrics.ascent() + r * 0.10
		painter.drawText(QPointF(rect.center().x() - metrics.horizontalAdvance(text) / 2, baseline), text)

	def _drawStale(self, painter: QPainter, frame: _Frame, snap: Snapshot, active):
		text = f'stale {formatAge(snap.staleAge)}'
		size = max(7.0, frame.radius * 0.32)
		font = self._font(active, 'body', size, QFont.Weight.Medium)
		metrics = QFontMetricsF(font)
		colour = self._token(active, 'muted')
		colour.setAlphaF(0.85)
		pad = frame.unit * 0.012
		painter.setFont(font)
		painter.setPen(colour)
		painter.drawText(QPointF(frame.inner.left() + pad, frame.inner.top() + pad + metrics.ascent()), text)

	def _paintDots(self, painter: QPainter, frame: _Frame, snap: Snapshot, active, close: bool, nodeColours: list):
		if self._motion == 'none' or snap.stale:
			return
		if self._motion == 'pulse':
			for link in snap.links:
				if not link.active:
					continue
				path = frame.paths[link.index]
				if path.isEmpty():
					continue
				phase = self._motionClock * 0.55 + link.index * 0.37
				alpha = 0.10 + 0.08 * (0.5 + 0.5 * math.sin(phase * 2.0 * math.pi))
				colour = QColor(self._linkColour(active, link, nodeColours))
				colour.setAlphaF(alpha)
				pen = QPen(colour, frame.widths[link.index] * 1.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
				painter.setPen(pen)
				painter.setBrush(Qt.BrushStyle.NoBrush)
				painter.drawPath(path)
			return
		dot_radius = max(1.5, frame.radius * 0.075)
		spacing = max(8.0, frame.unit * 0.115)
		for link in snap.links:
			if not link.active:
				continue
			path = frame.paths[link.index]
			if path.isEmpty():
				continue
			length = path.length()
			if length <= 0.0:
				continue
			share = link.share or 0.0
			count = max(1, min(8, int(round(length / spacing))))
			colour = QColor(self._linkColour(active, link, nodeColours))
			fade = max(0.25, min(1.0, share / max(ACTIVE_SHARE * 4.0, 1e-9)))
			colour.setAlphaF(min(1.0, fade))
			painter.setPen(Qt.PenStyle.NoPen)
			painter.setBrush(colour)
			phase = self._phase[link.index] if link.index < len(self._phase) else 0.0
			for t in dotPositions(count, phase):
				point = path.pointAtPercent(t)
				painter.drawEllipse(point, dot_radius, dot_radius)

	def paint(self, painter: QPainter, option=None, widget=None):
		rect = QRectF(self.marginRect)
		if rect.width() < 6 or rect.height() < 6:
			return
		try:
			painter.save()
			painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
			snap = self.snapshot()
			active = theme.active()
			if snap.placeholder:
				self._drawPlaceholder(painter, rect, active)
				return
			if not snap.nodes:
				return
			scale = abs(painter.worldTransform().m11()) or 1.0
			scale = max(0.5, min(4.0, float(scale)))
			self._paintInto(painter, rect, snap, scale)
			self._updateMotion()
		except Exception as error:  # noqa: BLE001 - a paint error must not take the dashboard down
			if self._paintError != repr(error):
				self._paintError = repr(error)
				log.exception(f'flow failed to paint: {error!r}')
		finally:
			painter.restore()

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

	@StateProperty(key='nodes', default=[], allowNone=False, sortOrder=0, after=_settingsChanged)
	def nodes(self) -> list:
		"""The nodes: `{name, key, icon, fill, hub, color, x, y, label}` each; `name` is unique and used by links."""
		return self._nodesRaw

	@nodes.setter
	def nodes(self, value):
		specs = parseNodes(value)
		self._nodesSpec = specs
		self._nodesRaw = [spec.toDict() for spec in specs]

	@nodes.decode
	def nodes(self, value):
		return value

	@nodes.encode
	def nodes(value):
		return value

	@StateProperty(key='links', default=[], allowNone=False, sortOrder=1, after=_settingsChanged)
	def links(self) -> list:
		"""The links: `{from, to}` between node names; `amount` is the `from` node's value unless given as a key, expression or number; `signed: true` lets a negative amount flow the other way."""
		return self._linksRaw

	@links.setter
	def links(self, value):
		specs = parseLinks(value, self._nodesSpec)
		self._linksSpec = specs
		self._linksRaw = [spec.toDict() for spec in specs]

	@links.decode
	def links(self, value):
		return value

	@links.encode
	def links(value):
		return value

	@StateProperty(key='layout', default='hub', allowNone=False, sortOrder=2, after=_dataChanged)
	def layout(self) -> str:
		"""`hub` (the hub at the centre, the others around it), `row` (nodes left to right) or `custom` (each node's `x`/`y`)."""
		return self._layout

	@layout.setter
	def layout(self, value):
		self._layout = parseLayout(value)

	@layout.decode
	def layout(self, value):
		return parseLayout(value)

	@StateProperty(key='motion', default='dots', allowNone=False, sortOrder=3, after=_motionChanged)
	def motionMode(self) -> str:
		"""`dots` (default: dots travelling along the links), `pulse` (a soft glow breathing on active links) or `none` (thickness alone)."""
		return self._motion

	@motionMode.setter
	def motionMode(self, value):
		self._motion = parseMotion(value)

	@motionMode.decode
	def motionMode(self, value):
		return parseMotion(value)

	@StateProperty(key='scale', default=None, allowNone=True, sortOrder=4, after=_dataChanged)
	def scale(self) -> Any:
		"""The reading that draws the thickest link, with its unit: `{max: 6 kW}`; omitted, the largest flow is full thickness."""
		return self._scaleRaw

	@scale.setter
	def scale(self, value):
		self._scaleSpec = parseScale(value)
		self._scaleRaw = value

	@scale.decode
	def scale(self, value):
		parseScale(value)
		return value

	@scale.encode
	def scale(value):
		return value

	@StateProperty(key='tolerance', default=None, allowNone=True, sortOrder=5, after=_dataChanged)
	def tolerance(self) -> Any:
		"""How far the hub's net inflow may differ from its own value before the `?` warning shows, e.g. `0.3 kW`; omitted, 5% of the scale."""
		return self._toleranceRaw

	@tolerance.setter
	def tolerance(self, value):
		self._toleranceSpec = parseTolerance(value)
		self._toleranceRaw = value

	@tolerance.decode
	def tolerance(self, value):
		parseTolerance(value)
		return value

	@tolerance.encode
	def tolerance(value):
		return value

	@StateProperty(key='detail', default='auto', allowNone=False, sortOrder=6, after=_viewChanged)
	def detailMode(self) -> str:
		"""`auto` (default) follows the dashboard's `density`; `room` shows big icons, labels and link thickness; `close` adds values, signed arrows, battery level, balance and the warning badge."""
		return self._detail

	@detailMode.setter
	def detailMode(self, value):
		self._detail = parseDetail(value)

	@detailMode.decode
	def detailMode(self, value):
		return parseDetail(value)

	@StateProperty(key='stale-after', default='15m', allowNone=True, sortOrder=7, after=_dataChanged)
	def staleAfter(self) -> Optional[str]:
		"""How long without a fresh reading before all motion stops and node values dim, default `15m`; `null` or `0` never stales."""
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
