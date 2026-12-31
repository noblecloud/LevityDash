"""The maths behind `type: flow`: nodes, links, layouts, balance, units and dot motion.

Qt-free, so the item and the tests share it. Values are plain numbers in the display unit;
`unitInfo` picks that unit (`scale.max` names it, else the first reading that has one) and
`convertRaw` turns readings and amounts into it. A link amount may be an expression that names
nodes (`min(solar, load)`); `rewriteNodeNames` replaces those names with the nodes' keys before
the expression parser sees the text. Signed amounts below zero reverse the flow; the width and
the dot motion follow the magnitude, so a sign change passes through zero without a jump.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import Any, Mapping, Optional, Sequence

from unitcorn import Measurement
from unitcorn.base import _Algebra

from LevityDash.lib.plugins.expressions import Expression, ExpressionError
from LevityDash.lib.stopunits import StopUnitError, family, measure, parseStop

__all__ = [
	'FlowError', 'LAYOUTS', 'MOTIONS', 'DETAILS', 'DEFAULT_LAYOUT', 'DEFAULT_MOTION', 'ACTIVE_SHARE',
	'NodeSpec', 'LinkSpec', 'ScaleSpec', 'DisplayUnit', 'FlowNode', 'FlowLink', 'Snapshot',
	'parseNodes', 'parseLinks', 'parseLayout', 'parseMotion', 'parseDetail', 'parseScale', 'parseTolerance',
	'parsePlacement', 'rewriteNodeNames', 'layoutPositions', 'hubIndex', 'unitInfo', 'unitText', 'convertRaw',
	'fractionOf', 'autoScale', 'signedFlow', 'balanceTolerance', 'buildSnapshot', 'dotPositions',
	'baseSpeed', 'formatNumber', 'formatValue', 'formatAge', 'numberOf',
]


class FlowError(ValueError):
	"""A `flow` setting or piece of data that cannot be read."""


LAYOUTS = ('hub', 'row', 'custom')
MOTIONS = ('dots', 'pulse', 'none')
DETAILS = ('auto', 'room', 'close')
DEFAULT_LAYOUT = 'hub'
DEFAULT_MOTION = 'dots'
#: A link whose magnitude is under this share of `scale.max` carries no motion (dots or pulse).
ACTIVE_SHARE = 0.01

#: Where a hub's non-hub nodes sit around it. Three surround it symmetrically (left, and a pair
#: right above/below); four or more are kept on an ellipse of `HUB_RX`/`HUB_RY`.
_HUB_RX = 0.36
_HUB_RY = 0.34
_HUB_LEFT = 0.16
_HUB_RIGHT = 0.84
_HUB_TOP = 0.22
_HUB_BOTTOM = 0.78
#: Row layout: first and last node centres as shares of the width.
_ROW_LEFT = 0.12
_ROW_RIGHT = 0.88

_NODE = re.compile(r'^[A-Za-z_][\w-]*$')
_SHARE = re.compile(r'^\s*([+-]?\d+(?:\.\d+)?)\s*(%)?\s*$')
_NODE_KEYS = frozenset({'name', 'key', 'icon', 'fill', 'hub', 'color', 'x', 'y', 'label'})
_LINK_KEYS = frozenset({'from', 'to', 'amount', 'signed', 'color'})


@dataclass(frozen=True)
class NodeSpec:
	"""One node of the diagram: its name, reading key, icon and optional battery-level fill."""
	name: str
	key: Optional[str] = None
	icon: str = ''
	fill: str = ''
	hub: bool = False
	color: Any = None
	x: Optional[float] = None
	y: Optional[float] = None
	label: str = ''

	@property
	def title(self) -> str:
		"""What the node is called on screen: `label`, or the name in words (`heat-pump` → `Heat Pump`)."""
		if self.label:
			return self.label
		return self.name.replace('-', ' ').replace('_', ' ').title()

	def toDict(self) -> dict:
		out: dict = {'name': self.name}
		if self.key:
			out['key'] = self.key
		if self.icon:
			out['icon'] = self.icon
		if self.fill:
			out['fill'] = self.fill
		if self.hub:
			out['hub'] = True
		if self.color is not None:
			out['color'] = self.color
		if self.x is not None:
			out['x'] = self.x
		if self.y is not None:
			out['y'] = self.y
		if self.label:
			out['label'] = self.label
		return out


@dataclass(frozen=True)
class LinkSpec:
	"""One link: `from` and `to` node names, an optional amount (key, expression or number) and `signed`."""
	fromName: str
	toName: str
	amount: Any = None
	signed: bool = False
	color: Any = None

	def toDict(self) -> dict:
		out: dict = {'from': self.fromName, 'to': self.toName}
		if self.amount is not None:
			out['amount'] = self.amount
		if self.signed:
			out['signed'] = True
		if self.color is not None:
			out['color'] = self.color
		return out


@dataclass(frozen=True)
class ScaleSpec:
	"""`scale: {max: 6 kW}`: the reading that draws the thickest link, and its unit if it named one."""
	maximum: float
	unit: Optional[str] = None


@dataclass(frozen=True)
class DisplayUnit:
	"""The unit the item draws and converts into: a unitcorn class and the symbol written after numbers."""
	cls: Optional[type] = None
	symbol: str = ''


@dataclass
class FlowNode:
	"""A node as one snapshot sees it."""
	index: int
	name: str
	label: str
	key: Optional[str]
	icon: str
	hub: bool
	color: Any
	cx: float
	cy: float
	value: Optional[float]
	missing: bool
	fill: Optional[float] = None
	raw: Any = None


@dataclass
class FlowLink:
	"""A link as one snapshot sees it; `source`/`target` follow the sign, `fromIndex`/`toIndex` are nominal."""
	index: int
	fromName: str
	toName: str
	fromIndex: int
	toIndex: int
	source: int
	target: int
	amount: Optional[float]
	magnitude: Optional[float]
	share: Optional[float]
	signed: bool
	color: Any
	dashed: bool
	active: bool


@dataclass
class Snapshot:
	"""Everything the painter needs, worked out once when the data or a setting changes."""
	nodes: list[FlowNode] = field(default_factory=list)
	links: list[FlowLink] = field(default_factory=list)
	unit: str = ''
	scaleMax: float = 1.0
	hub: Optional[int] = None
	net: Optional[float] = None
	balanceOff: Optional[float] = None
	balanceWarn: bool = False
	balanceTolerance: float = 0.0
	stale: bool = False
	staleAge: float = 0.0
	loaded: bool = False
	reported: bool = False
	placeholder: bool = False

	@property
	def balance(self) -> Optional[float]:
		"""The balance figure: how much the flowing links bring into the hub."""
		return self.net


# -- settings ---------------------------------------------------------------------------------

def _flag(value) -> bool:
	if isinstance(value, bool):
		return value
	if value is None:
		return False
	if isinstance(value, str):
		return value.strip().lower() in ('1', 'true', 'yes', 'on')
	try:
		return bool(value)
	except Exception:  # noqa: BLE001
		return False


def parsePlacement(value, what: str = 'x') -> Optional[float]:
	"""A node position in the layout box: `0.2` (a share), `'20%'`, or None."""
	if value is None:
		return None
	if isinstance(value, bool):
		raise FlowError(f'{what} is {value!r}; write a share such as 20% or 0.2')
	if isinstance(value, (int, float)):
		placement = float(value)
	elif isinstance(value, str) and (match := _SHARE.match(value)):
		placement = float(match.group(1))
		if match.group(2):
			placement /= 100.0
	else:
		raise FlowError(f'{what} is {value!r}; write a share such as 20% or 0.2')
	if not 0.0 <= placement <= 1.0:
		raise FlowError(f'{what} is {value!r}; it must be from 0 to 100%')
	return placement


def parseNodes(value) -> list[NodeSpec]:
	"""The `nodes` list: `{name, key, icon, fill, hub, color, x, y, label}` per node."""
	if value is None:
		return []
	if not isinstance(value, (list, tuple)):
		raise FlowError(f'nodes is {value!r}; it is a list of {{name, key}} nodes')
	out: list[NodeSpec] = []
	seen: set[str] = set()
	for n, entry in enumerate(value, start=1):
		if isinstance(entry, NodeSpec):
			spec = entry
			if spec.name in seen:
				raise FlowError(f'node {n} is named {spec.name!r} again; node names must be unique')
			seen.add(spec.name)
			out.append(spec)
			continue
		if not isinstance(entry, Mapping):
			raise FlowError(f'node {n} is {entry!r}; it is a mapping')
		unknown = set(entry) - _NODE_KEYS
		if unknown:
			raise FlowError(
				f'node {n} has unknown setting{"s" if len(unknown) > 1 else ""} {", ".join(sorted(map(str, unknown)))}; '
				f'it takes {", ".join(sorted(_NODE_KEYS))}'
			)
		name = entry.get('name')
		if not isinstance(name, str) or not name.strip():
			raise FlowError(f'node {n} needs a name')
		name = name.strip()
		if not _NODE.match(name):
			raise FlowError(f'node {n} name is {name!r}; it is one word such as solar or heat-pump')
		if name in seen:
			raise FlowError(f'node {n} is named {name!r} again; node names must be unique')
		seen.add(name)
		key = entry.get('key')
		if key is not None:
			if not isinstance(key, str) or not key.strip():
				raise FlowError(f'node {name!r} key is {key!r}; it is a key such as home.solar.power')
			key = key.strip()
		icon = entry.get('icon')
		if icon is not None and not isinstance(icon, str):
			raise FlowError(f'node {name!r} icon is {icon!r}; it is an icon name such as kl:sun')
		fill = entry.get('fill')
		if fill is not None:
			if not isinstance(fill, str) or not fill.strip():
				raise FlowError(f'node {name!r} fill is {fill!r}; it is a key or expression')
			fill = fill.strip()
		label = entry.get('label')
		if label is not None and not isinstance(label, str):
			raise FlowError(f'node {name!r} label is {label!r}; it is words')
		x = parsePlacement(entry.get('x'), f'node {name!r} x')
		y = parsePlacement(entry.get('y'), f'node {name!r} y')
		out.append(NodeSpec(
			name=name, key=key, icon=(icon or '').strip(), fill=fill or '', hub=_flag(entry.get('hub')),
			color=entry.get('color'), x=x, y=y, label=(label or '').strip(),
		))
	return out


def rewriteNodeNames(text: str, nodes: Sequence[NodeSpec]) -> str:
	"""`min(solar, load)` with the node names replaced by their keys; dotted keys are left alone."""
	lookup = {node.name: node.key for node in nodes}
	if not lookup:
		return text
	names = sorted(lookup, key=len, reverse=True)
	pattern = re.compile(r'(?<![\w.])(?P<name>' + '|'.join(map(re.escape, names)) + r')(?![\w.])')

	def replace(match: re.Match) -> str:
		name = match.group('name')
		key = lookup[name]
		if not key:
			raise FlowError(f'{text!r} names node {name!r}, which has no key to read')
		return key

	return pattern.sub(replace, text)


def parseLinks(value, nodes: Sequence[NodeSpec]) -> list[LinkSpec]:
	"""The `links` list: `{from, to, amount, signed, color}`; names must be nodes, amounts valid expressions."""
	if value is None:
		return []
	if not isinstance(value, (list, tuple)):
		raise FlowError(f'links is {value!r}; it is a list of {{from, to}} links')
	names = {node.name for node in nodes}
	out: list[LinkSpec] = []
	for n, entry in enumerate(value, start=1):
		if isinstance(entry, LinkSpec):
			out.append(entry)
			continue
		if not isinstance(entry, Mapping):
			raise FlowError(f'link {n} is {entry!r}; it is a mapping')
		unknown = set(entry) - _LINK_KEYS
		if unknown:
			raise FlowError(
				f'link {n} has unknown setting{"s" if len(unknown) > 1 else ""} {", ".join(sorted(map(str, unknown)))}; '
				f'it takes {", ".join(sorted(_LINK_KEYS))}'
			)
		fromName = entry.get('from')
		toName = entry.get('to')
		for side, name in (('from', fromName), ('to', toName)):
			if not isinstance(name, str) or not name.strip():
				raise FlowError(f'link {n} needs {side}')
			if name.strip() not in names:
				known = ', '.join(sorted(names)) or 'none'
				raise FlowError(f'link {n} {side} is {name.strip()!r}; no node by that name (nodes: {known})')
		fromName, toName = fromName.strip(), toName.strip()
		if fromName == toName:
			raise FlowError(f'link {n} goes from {fromName!r} to itself')
		amount = entry.get('amount')
		if amount is not None:
			if isinstance(amount, bool):
				raise FlowError(f'link {n} amount is {amount!r}; it is a key, an expression or a number')
			if isinstance(amount, (int, float)):
				amount = float(amount)
			elif isinstance(amount, str):
				text = amount.strip()
				if not text:
					raise FlowError(f'link {n} amount is empty; it is a key or an expression')
				if text not in names:
					try:
						Expression.parse(rewriteNodeNames(text, nodes))
					except (ExpressionError, FlowError) as error:
						raise FlowError(f'link {n} amount: {error}') from None
				amount = text
			else:
				raise FlowError(f'link {n} amount is {amount!r}; it is a key, an expression or a number')
		out.append(LinkSpec(fromName=fromName, toName=toName, amount=amount, signed=_flag(entry.get('signed')), color=entry.get('color')))
	return out


def parseLayout(value) -> str:
	if value is None:
		return DEFAULT_LAYOUT
	name = str(value).strip().lower()
	if name not in LAYOUTS:
		raise FlowError(f'layout must be one of {", ".join(LAYOUTS)}, not {value!r}')
	return name


def parseMotion(value) -> str:
	if value is None:
		return DEFAULT_MOTION
	name = str(value).strip().lower()
	if name not in MOTIONS:
		raise FlowError(f'motion must be one of {", ".join(MOTIONS)}, not {value!r}')
	return name


def parseDetail(value) -> str:
	if value is None:
		return 'auto'
	name = str(value).strip().lower()
	if name not in DETAILS:
		raise FlowError(f'detail must be one of {", ".join(DETAILS)}, not {value!r}')
	return name


def _quantity(value, what: str) -> tuple[float, Optional[str]]:
	"""`6 kW` or `6` as `(number, unit or None)`."""
	if isinstance(value, bool) or value is None:
		raise FlowError(f'{what} must be a number, optionally with a unit such as 6 kW, not {value!r}')
	if isinstance(value, (int, float)):
		number, unit = float(value), None
	elif isinstance(value, str):
		parsed = parseStop(value)
		if parsed is None:
			raise FlowError(f'{what} is {value!r}; write a number with an optional unit such as 6 kW')
		number, unit = parsed
		if unit is not None:
			try:
				measure(1, unit)
			except StopUnitError as error:
				raise FlowError(f'{what}: {error}') from None
	else:
		raise FlowError(f'{what} is {value!r}; write a number with an optional unit such as 6 kW')
	if not math.isfinite(number):
		raise FlowError(f'{what} must be a finite number, not {value!r}')
	return float(number), unit


def parseScale(value) -> Optional[ScaleSpec]:
	"""`scale: {max: 6 kW}` (or a bare `6 kW`): the magnitude that draws the thickest link."""
	if value is None or value == '':
		return None
	raw = value
	if isinstance(value, Mapping):
		unknown = set(value) - {'max'}
		if unknown:
			raise FlowError(
				f'scale has unknown setting{"s" if len(unknown) > 1 else ""} {", ".join(sorted(map(str, unknown)))}; '
				f'it takes max'
			)
		if 'max' not in value:
			raise FlowError('scale needs max, as in {max: 6 kW}')
		raw = value['max']
	number, unit = _quantity(raw, 'scale.max')
	if number <= 0:
		raise FlowError(f'scale.max is {raw!r}; it must be more than zero')
	return ScaleSpec(maximum=number, unit=unit)


def parseTolerance(value) -> Optional[tuple[float, Optional[str]]]:
	"""The balance tolerance: `0.3 kW` or `0.3`; None uses 5% of the scale."""
	if value is None or value == '':
		return None
	number, unit = _quantity(value, 'tolerance')
	if number < 0:
		raise FlowError(f'tolerance is {value!r}; it cannot be negative')
	return number, unit


# -- layout -----------------------------------------------------------------------------------

def hubIndex(nodes: Sequence[NodeSpec], layout: str = DEFAULT_LAYOUT) -> Optional[int]:
	"""The node balance is checked against: the one marked `hub: true`, else the first node in `hub` layout."""
	for index, node in enumerate(nodes):
		if node.hub:
			return index
	if layout == 'hub' and nodes:
		return 0
	return None


def _rowX(index: int, count: int) -> float:
	if count <= 1:
		return 0.5
	return _ROW_LEFT + (_ROW_RIGHT - _ROW_LEFT) * index / (count - 1)


def layoutPositions(nodes: Sequence[NodeSpec], layout: str = DEFAULT_LAYOUT) -> dict[str, tuple[float, float]]:
	"""Node centres as `(x, y)` shares of the layout box, for `hub`, `row` or `custom`."""
	count = len(nodes)
	if not count:
		return {}
	if layout == 'custom':
		return {
			node.name: (
				node.x if node.x is not None else _rowX(i, count),
				node.y if node.y is not None else 0.5,
			)
			for i, node in enumerate(nodes)
		}
	if layout == 'row':
		return {node.name: (_rowX(i, count), 0.5) for i, node in enumerate(nodes)}
	hub = hubIndex(nodes, layout)
	assert hub is not None
	out: dict[str, tuple[float, float]] = {nodes[hub].name: (0.5, 0.5)}
	others = [i for i in range(count) if i != hub]
	n = len(others)
	if n == 1:
		out[nodes[others[0]].name] = (_HUB_LEFT, 0.5)
		return out
	if n == 2:
		out[nodes[others[0]].name] = (_HUB_LEFT, 0.5)
		out[nodes[others[1]].name] = (_HUB_RIGHT, 0.5)
		return out
	if n == 3:
		# Left, and a pair above and below on the right: symmetric in extent with the hub centred.
		out[nodes[others[0]].name] = (_HUB_LEFT, 0.5)
		out[nodes[others[1]].name] = (_HUB_RIGHT, _HUB_TOP)
		out[nodes[others[2]].name] = (_HUB_RIGHT, _HUB_BOTTOM)
		return out
	for k, i in enumerate(others):
		angle = math.pi + 2.0 * math.pi * k / n
		out[nodes[i].name] = (0.5 + _HUB_RX * math.cos(angle), 0.5 + _HUB_RY * math.sin(angle))
	return out


# -- units and values -------------------------------------------------------------------------

def _dimension(cls: type) -> Any:
	"""What a unit class measures: its exponent vector when unitcorn's algebra has one, else its family."""
	try:
		return _Algebra.vectorOf(cls(1))
	except Exception:  # noqa: BLE001 - a unit the algebra has no dimension for (percentage, count)
		return family(cls)


def unitText(measurement) -> str:
	"""The unit symbol a measurement writes after its number (`kW`, `%`)."""
	return str(getattr(measurement, 'unit', '') or getattr(measurement, 'unit_symbol', '') or '')


def unitInfo(raws: Sequence[Any], scale: Optional[ScaleSpec] = None) -> DisplayUnit:
	"""The unit the item reads in: `scale.max`'s unit when it names one, else the first reading's."""
	if scale is not None and scale.unit:
		try:
			sample = measure(1, scale.unit)
			return DisplayUnit(type(sample), unitText(sample))
		except StopUnitError:
			pass
	for raw in raws:
		if isinstance(raw, Measurement):
			return DisplayUnit(type(raw), unitText(raw))
	return DisplayUnit(None, '')


def convertRaw(raw, display: DisplayUnit) -> Optional[float]:
	"""A reading in the display unit as a plain number, or None when it is not a number."""
	if raw is None or isinstance(raw, bool):
		return None
	if isinstance(raw, Measurement):
		cls = display.cls
		if cls is not None and _dimension(cls) == _dimension(type(raw)):
			try:
				return float(cls(raw))
			except Exception:  # noqa: BLE001 - a unit the conversion refuses falls back to the raw number
				pass
		try:
			return float(raw)
		except (TypeError, ValueError):
			return None
	try:
		number = float(raw)
	except (TypeError, ValueError):
		return None
	return None if math.isnan(number) else number


def numberOf(raw) -> Optional[float]:
	"""Any raw reading as a plain number (fills and tests); None when it is not a number."""
	if isinstance(raw, bool) or raw is None:
		return None
	try:
		number = float(raw)
	except (TypeError, ValueError):
		return None
	return None if math.isnan(number) else number


def fractionOf(raw) -> Optional[float]:
	"""A level (battery fill) as 0..1: values over 1 are whole percents (`78` is 0.78)."""
	number = numberOf(raw)
	if number is None:
		return None
	if number > 1.0:
		number /= 100.0
	return max(0.0, min(1.0, number))


def autoScale(amounts: Sequence[Optional[float]]) -> float:
	"""`scale.max` when it is not written: the largest magnitude, or 1 when everything is zero or unknown."""
	magnitudes = [abs(float(amount)) for amount in amounts if amount is not None and math.isfinite(float(amount))]
	largest = max(magnitudes) if magnitudes else 0.0
	return largest if largest > 0 else 1.0


def signedFlow(amount: Optional[float], signed: bool) -> tuple[Optional[float], bool]:
	"""`(magnitude, reversed)`: a signed negative amount flows the other way; an unsigned negative is zero."""
	if amount is None:
		return None, False
	if signed:
		return abs(amount), amount < 0
	return max(0.0, amount), False


def balanceTolerance(scaleMax: float, explicit: Optional[float] = None) -> float:
	"""How far the hub's inflow may differ from its own value before the balance warning shows."""
	if explicit is not None:
		return max(0.0, float(explicit))
	return max(0.0, abs(float(scaleMax)) * 0.05)


# -- snapshot ---------------------------------------------------------------------------------

def buildSnapshot(
	nodes: Sequence[NodeSpec],
	positions: Mapping[str, tuple[float, float]],
	values: Sequence[Optional[float]],
	fills: Sequence[Optional[float]],
	links: Sequence[LinkSpec],
	amounts: Sequence[Optional[float]],
	raws: Sequence[Any] = (),
	*,
	hub: Optional[int] = None,
	unit: str = '',
	scaleMax: float = 1.0,
	tolerance: float = 0.0,
	stale: bool = False,
	staleAge: float = 0.0,
	loaded: bool = False,
	reported: bool = False,
) -> Snapshot:
	"""Combine node values and link amounts into the one snapshot the painter reads."""
	flow_nodes: list[FlowNode] = []
	byName: dict[str, int] = {}
	for index, node in enumerate(nodes):
		cx, cy = positions.get(node.name, (0.5, 0.5))
		value = values[index] if index < len(values) else None
		fill = fills[index] if index < len(fills) else None
		raw = raws[index] if index < len(raws) else None
		flow_nodes.append(FlowNode(
			index=index, name=node.name, label=node.title, key=node.key, icon=node.icon, hub=node.hub,
			color=node.color, cx=cx, cy=cy, value=value, missing=value is None, fill=fill, raw=raw,
		))
		byName[node.name] = index

	flow_links: list[FlowLink] = []
	scale = scaleMax if scaleMax and scaleMax > 0 else 1.0
	for index, link in enumerate(links):
		amount = amounts[index] if index < len(amounts) else None
		magnitude, reversed_ = signedFlow(amount, link.signed)
		fromIndex = byName[link.fromName]
		toIndex = byName[link.toName]
		missingEnd = flow_nodes[fromIndex].missing or flow_nodes[toIndex].missing
		dashed = amount is None or missingEnd
		share = None if magnitude is None else magnitude / scale
		active = bool(
			magnitude is not None and magnitude > 0 and share is not None and share >= ACTIVE_SHARE and not dashed
		)
		source, target = (toIndex, fromIndex) if reversed_ else (fromIndex, toIndex)
		flow_links.append(FlowLink(
			index=index, fromName=link.fromName, toName=link.toName, fromIndex=fromIndex, toIndex=toIndex,
			source=source, target=target, amount=amount, magnitude=magnitude, share=share, signed=link.signed,
			color=link.color, dashed=dashed, active=active,
		))

	net: Optional[float] = None
	balance_off: Optional[float] = None
	warn = False
	if hub is not None and 0 <= hub < len(flow_nodes):
		total = 0.0
		unknown = False
		for link in flow_links:
			if link.fromIndex == hub and link.toIndex == hub:
				continue
			if link.fromIndex != hub and link.toIndex != hub:
				continue
			if link.magnitude is None:
				unknown = True
				break
			if link.source == hub:
				total -= link.magnitude
			else:
				total += link.magnitude
		if not unknown:
			net = total
		hub_value = flow_nodes[hub].value
		if net is not None and hub_value is not None:
			balance_off = net - hub_value
			warn = abs(balance_off) > tolerance + 1e-9

	return Snapshot(
		nodes=flow_nodes, links=flow_links, unit=unit, scaleMax=scale, hub=hub, net=net, balanceOff=balance_off,
		balanceWarn=warn, balanceTolerance=tolerance, stale=stale, staleAge=staleAge, loaded=loaded,
		reported=reported, placeholder=bool(flow_nodes) and not reported and not loaded,
	)


# -- motion -----------------------------------------------------------------------------------

def dotPositions(count: int, phase: float) -> list[float]:
	"""Positions along the nominal `from`→`to` curve (0..1) of `count` evenly spaced dots; `phase` may be any sign."""
	if count <= 0:
		return []
	step = 1.0 / count
	base = float(phase) % 1.0
	return [((k * step) + base) % 1.0 for k in range(count)]


def baseSpeed(room: bool = False) -> float:
	"""The fastest dot travel, in link lengths per second: slow across the room, quicker up close."""
	return 0.10 if room else 0.22


# -- words ------------------------------------------------------------------------------------

def formatNumber(value: Optional[float]) -> str:
	if value is None:
		return '—'
	number = float(value)
	if abs(number - round(number)) < 1e-9:
		return str(int(round(number)))
	if abs(number) >= 100:
		return f'{number:.0f}'
	return f'{number:.1f}'.rstrip('0').rstrip('.')


def formatValue(number: Optional[float], symbol: str = '') -> str:
	"""A number and its unit symbol: `2.4 kW`, `78%`, `—` with no value."""
	text = formatNumber(number)
	if not symbol:
		return text
	if symbol in ('°', '%', '°C', '°F'):
		return f'{text}{symbol}'
	return f'{text} {symbol}'


def formatAge(seconds: float) -> str:
	"""How long without a fresh reading: `just now`, `25 min ago`, `2 h ago`."""
	seconds = max(0.0, float(seconds))
	if seconds < 45:
		return 'just now'
	if seconds < 3600:
		return f'{max(1, int(round(seconds / 60)))} min ago'
	if seconds < 48 * 3600:
		return f'{int(round(seconds / 3600))} h ago'
	return f'{int(seconds / 86400)} d ago'
