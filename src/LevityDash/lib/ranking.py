"""`preset: ranking`: the biggest few of a set, sorted, with a bar behind each.

A row is a name, a bar, a reading and (up close) the change since a minute ago. The rows live in a
`sorted-stack`, which ranks them by each row's key and glides them past each other when the order
changes. Rows come either from a fixed list of keys or from a numbered-slot source (`.N.name` and
`.N.cpu`, plus `.count`), the same slot spelling `lib/feed.py` reads.

	- preset: ranking
	  geometry: {x: 4%, y: 20%, width: 40%, height: 60%}
	  props:
	    limit: 5
	    order: desc
	    scale: shared               # shared | each | fixed
	    rows:                       # a fixed set of keys ...
	      - {label: Kitchen, key: power.kitchen}
	      - {label: Garage,  key: power.garage}
	      - {label: Office,  key: power.office}
	    # ... or a changing set from numbered slots:
	    # prefix: system.process.top
	    # slots: 12
	    other: true                 # fold the rows past limit into one "Others" row

Two sizes: `close` shows 5 to 8 rows with readings, change ticks and "Others"; `room` shows 3 rows
with a label and a bar only, the leader's bar in the accent colour. `scale: shared` makes every bar
share the largest reading's scale; `each` keeps each bar's own unit range; `fixed` uses `min`/`max`.

Slot keys are spelled in one place, `slot()` (and `countKey()` for the list's total), so a real list
value later changes only those readers. A slot row is hidden by `when:` until the count reaches it
and its name slot is set. A fixed row whose key has no reading sorts last and shows an empty bar.
"""
import re
from typing import Any, Dict, List, Optional

from LevityDash.lib import feed

__all__ = ['build', 'PROPS', 'NAME', 'slot', 'countKey']

NAME = 'ranking'

#: property name -> (default, doc). The order is the order of the Studio's property list.
PROPS: Dict[str, tuple] = {
	'rows': ([], 'The fixed rows: a list of {label, key} mappings, in any order (the stack sorts them)'),
	'prefix': (None, 'Slot form: read <prefix>.N.name and <prefix>.N.cpu for N from 1 to slots, and <prefix>.count'),
	'slots': (12, 'How many numbered slots the prefix form reads'),
	'limit': (None, 'Most rows drawn; unset is 5 close and 3 across the room'),
	'order': ('desc', 'desc (largest first, the default) or asc (smallest first); a key with no value sorts last either way'),
	'scale': ('shared', 'shared (every bar uses the largest row value), each (each bar its own unit range) or fixed (min to max)'),
	'min': (0, 'Bottom of the bar scale: the shared scale, and the fixed scale'),
	'max': (100, 'Top of the fixed bar scale (shared takes the largest row value instead; unset scales the full range)'),
	'other': (False, 'Fold the rows past limit into one Others row, placed last and showing their total'),
	'otherLabel': ('Others', 'Label of the folded row'),
	'title': (None, 'The card title; null for no header'),
	'change': (True, 'Show the change since changeWindow up close, with an up or down tick'),
	'changeWindow': ('1m', 'How far back the change is measured (a duration such as 1m or 30s)'),
	'changeAnimation': ('roll', 'change-animation on the value readings; none turns it off'),
	'size': ('close', 'close (5 to 8 rows with readings and change) or room (3 rows, label and bar only)'),
	'staleAfter': ('15m', 'No new value for this long dims the list and keeps its order frozen (null turns it off)'),
	'transition': ('350ms', 'How long a row takes to glide to its new slot; 0 jumps'),
	'spacing': ('2%', 'Space between rows, as a share of the card'),
	'padding': ('$space_3', 'Padding between the card edge and its content'),
	'titleHeight': ('0.55cm', 'Height of the card header title'),
	'titleGroup': ('global.title', 'Size group of the row labels across the room'),
	'valueGroup': ('global.value', 'Size group of the row readings up close'),
	'titleColor': ('$muted', 'Colour of the card title and row labels'),
	'rowColor': ('$text', 'Colour of the row labels'),
	'valueColor': ('$text', 'Colour of the row readings'),
	'changeColor': ('$muted', 'Colour of the change tick and its reading'),
	'barColor': ('$muted', 'Colour of a bar that is not leading'),
	'leaderColor': ('$accent', 'Colour of the leader’s bar (set it to barColor for no highlight)'),
	'trackColor': ('$rule', 'Colour of the track under each bar'),
	'barWeight': ('42%', 'Thickness of a bar, as a share of its row’s height'),
	'barRadius': ('round', 'Cap of the bar fill and track: round, square or flat'),
	'titleFont': ('$display', 'Font of the card title and row labels'),
	'valueFont': ('$display', 'Font of the readings'),
	'changeFont': ('$body', 'Font of the change tick and its reading'),
}

_SIZE = ('close', 'room')
_ORDER = ('desc', 'asc')
_SCALE = ('shared', 'each', 'fixed')
_PREFIX = re.compile(r'^[\w-]+(?:[\w-]+)*$')
_DURATION = re.compile(r'^\s*(?:\d+(?:\.\d+)?)\s*(?:ms|s|m|h|d)?\s*$')
_SLOT_PREFIX = re.compile(r'^[\w-]+(?:[\w.-]+)*$')
_CAPS = ('round', 'square', 'flat')
_MAX_ROWS = 60


def slot(prefix: str, n: int, field: str) -> str:
	"""The key of one slot field: `<prefix>.<n>.<field>`. The one place ranking's slot keys are spelled."""
	return feed.slot(prefix, n, field)


def countKey(prefix: str) -> str:
	"""The key holding how many slots the source fills. The one place its spelling lives."""
	return feed.count(prefix)


def _text(value: Any, what: str) -> str:
	if not isinstance(value, str) or not value.strip():
		raise ValueError(f'{what} must be text, not {value!r}')
	return value.strip()


def _number(value: Any, what: str, low: float = -1e9, high: float = 1e9) -> float:
	if isinstance(value, bool) or not isinstance(value, (int, float)):
		raise ValueError(f'{what} must be a number, not {value!r}')
	if not low <= value <= high:
		raise ValueError(f'{what} is {value:g}; it must be from {low:g} to {high:g}')
	return float(value)


def _whole(value: Any, what: str, low: int, high: int) -> int:
	if isinstance(value, bool) or not isinstance(value, (int, float)) or int(value) != value:
		raise ValueError(f'{what} must be a whole number, not {value!r}')
	if not low <= value <= high:
		raise ValueError(f'{what} is {value:g}; it must be from {low} to {high}')
	return int(value)


def _oneOf(value: Any, what: str, choices: tuple) -> str:
	if not isinstance(value, str) or value.strip().casefold() not in choices:
		raise ValueError(f'{what} is {value!r}; it is {", ".join(choices[:-1])} or {choices[-1]}')
	return value.strip().casefold()


def _rows(value: Any) -> List[dict]:
	if value is None:
		return []
	if not isinstance(value, list):
		raise ValueError(f'rows must be a list of {{label, key}} mappings, not {value!r}')
	rows = []
	for index, row in enumerate(value, start=1):
		if not isinstance(row, dict):
			raise ValueError(f'row {index} must be a mapping with label and key, not {row!r}')
		key = row.get('key')
		if not isinstance(key, str) or not key.strip():
			raise ValueError(f'row {index} has no key; write {{label: ..., key: <key or expression>}}')
		label = row.get('label', key)
		if not isinstance(label, str) or not label.strip():
			raise ValueError(f'row {index} has an empty label; give label a name or omit it')
		rows.append({'label': label.strip(), 'key': key.strip()})
	return rows


def _sumExpression(keys: List[str]) -> str:
	return ' + '.join(f'({key})' for key in keys)


def _maxExpression(keys: List[str]) -> str:
	unique = list(dict.fromkeys(keys))
	if len(unique) == 1:
		return unique[0]
	return f'max({", ".join(unique)})'


def _labelValueLabel(props: Dict[str, Any], size: str) -> dict:
	label: Dict[str, Any] = {
		'alignment': 'CenterLeft',
		'color': props['rowColor'],
		'font': props['titleFont'],
		'margins': 0,
		'text-height': '70%' if size == 'room' else '62%',
	}
	if size == 'room':
		label['matchingGroup'] = {'group': props['titleGroup'], 'matchAll': True}
	return label


def _labelItem(props: Dict[str, Any], row: dict, size: str, key: Optional[str] = None) -> dict:
	label = _labelValueLabel(props, size)
	if key is not None:
		return {
			'type': 'realtime.text', 'key': key, 'title': False,
			'display': {'unitPosition': 'Hidden', 'valueLabel': label},
			'grid': {'column': 1, 'row': 1},
		}
	return {
		'type': 'text', 'text': row['label'],
		**{k: v for k, v in label.items() if k != 'alignment'},
		'alignment': 'CenterLeft',
		'grid': {'column': 1, 'row': 1},
	}


def _valueLabelConfig(props: Dict[str, Any]) -> dict:
	label: Dict[str, Any] = {
		'alignment': 'CenterRight',
		'color': props['valueColor'],
		'font': props['valueFont'],
		'text-height': '62%',
	}
	if props['valueGroup']:
		label['matchingGroup'] = {'group': props['valueGroup'], 'matchAll': True}
	if props['changeAnimation']:
		label['change-animation'] = props['changeAnimation']
	return label


def _valueItem(props: Dict[str, Any], key: str, size: str) -> dict:
	return {
		'type': 'realtime.text', 'key': key, 'title': False,
		'display': {'unitPosition': 'Inline', 'valueLabel': _valueLabelConfig(props)},
		'grid': {'column': 2, 'row': 1},
	}


def _changeItem(props: Dict[str, Any], key: str) -> List[dict]:
	window = props['changeWindow']
	then = f'at({key}, -{window})'
	change = f'({key}) - {then}'
	arrow = {
		'alignment': 'Center', 'color': props['changeColor'], 'font': props['changeFont'], 'text-height': '34%',
		'grid': {'column': 3, 'row': 1},
	}
	delta = {
		'alignment': 'CenterRight', 'color': props['changeColor'], 'font': props['changeFont'], 'text-height': '40%',
	}
	def shown(expression: str) -> dict:
		return {'of': expression, 'from': [0.5, 1], 'to': [0, 1], 'fallback': 0}
	sign = f'sign({change})'
	return [
		{'type': 'text', 'text': '▲', 'opacity': shown(sign), **arrow},
		{'type': 'text', 'text': '▼', 'opacity': {'of': sign, 'from': [-1, -0.5], 'to': [1, 0], 'fallback': 0}, **arrow},
		{
			'type': 'realtime.text', 'key': change, 'title': False,
			'display': {'unitPosition': 'Hidden', 'format': '+', 'valueLabel': delta},
			'grid': {'column': 4, 'row': 1},
		},
	]


def _barFillColor(props: Dict[str, Any], key: str, keys: List[str], leader: bool) -> Any:
	if not leader or not keys or props['leaderColor'] == props['barColor']:
		return props['barColor']
	normalised = f'({key}) / ({_maxExpression(keys)}) * 100'
	return {
		'scale': {0: props['barColor'], 99.5: props['barColor'], 100: props['leaderColor']},
		'of': normalised,
		'step': True,
		'fallback': props['barColor'],
	}


def _barItems(props: Dict[str, Any], key: str, keys: List[str], size: str, *, leader: bool = True) -> dict:
	span = 4 if size == 'close' else 1
	display: Dict[str, Any] = {
		'orientation': 'horizontal',
		'track': {'weight': props['barWeight'], 'color': props['trackColor']},
		'fill': {
			'color': _barFillColor(props, key, keys, leader),
			'cap': props['barRadius'],
		},
		'value-label': {'visible': False},
		'unit-label': {'visible': False},
	}
	if props['scale'] != 'each':
		display['range'] = {'min': props['min'], 'max': props['max']}
	return {
		'type': 'realtime.bar', 'key': key, 'title': False, 'display': display,
		'grid': {'column': 1, 'row': 2, 'column-span': span},
	}


def _row(props: Dict[str, Any], row: dict, size: str, keys: List[str], *, labelKey: Optional[str] = None, sortOther: bool = False) -> dict:
	key = row['key']
	grid: Dict[str, Any] = {
		'columns': ['1fr', 'auto', '6%', '14%'] if size == 'close' else ['1fr'],
		'rows': ['1.2fr', '0.55fr'] if size == 'close' else ['1.15fr', '0.55fr'],
		'gap': ['0.06cm', '2%'] if size == 'close' else ['0.08cm', '0%'],
	}
	items: List[dict] = [_labelItem(props, row, size, key=labelKey), _barItems(props, key, keys, size, leader=not sortOther)]
	if size == 'close':
		items.append(_valueItem(props, key, size))
		if props['change'] and not sortOther:
			items.extend(_changeItem(props, key))
	gridItem = {'type': 'grid', 'grid': grid, 'items': items}
	if sortOther:
		gridItem['sort-other'] = True
	else:
		gridItem['sort-key'] = key
	return gridItem


def _frame(props: Dict[str, Any], body: dict) -> dict:
	if props['title'] is None:
		return body
	return {
		'type': 'stack', 'direction': 'Vertical', 'spacing': '$space_1',
		'items': [
			{'type': 'text', 'text': props['title'], 'size': props['titleHeight'],
			 'color': props['titleColor'], 'font': props['titleFont'], 'alignment': 'CenterLeft'},
			{**body, 'flex': {'grow': 1}},
		],
	}


def build(props: Dict[str, Any]) -> dict:
	size = _oneOf(props['size'], 'size', _SIZE)
	order = _oneOf(props['order'], 'order', _ORDER)
	scale = _oneOf(props['scale'], 'scale', _SCALE)
	rows = _rows(props['rows'])
	prefix = props['prefix']
	if prefix is not None:
		if not isinstance(prefix, str) or not _SLOT_PREFIX.match(prefix.strip()):
			raise ValueError(f'prefix is {prefix!r}; it is a key prefix such as queue or system.process.top')
		prefix = prefix.strip()
		if rows:
			raise ValueError('give rows or prefix, not both: rows is a fixed list, prefix reads numbered slots')
	limit = props['limit']
	if limit is None:
		limit = 3 if size == 'room' else 5
	limit = _whole(limit, 'limit', 1, _MAX_ROWS)
	slots = _whole(props['slots'], 'slots', 1, _MAX_ROWS)
	if not isinstance(props['other'], bool):
		raise ValueError(f'other must be true or false, not {props["other"]!r}')
	if not isinstance(props['change'], bool):
		raise ValueError(f'change must be true or false, not {props["change"]!r}')
	for name in ('min', 'max'):
		if isinstance(props[name], bool) or not isinstance(props[name], (int, float)):
			raise ValueError(f'{name} must be a number, not {props[name]!r}')
	if props['min'] >= props['max']:
		raise ValueError(f'min {props["min"]:g} must be below max {props["max"]:g}')
	window = props['changeWindow']
	if isinstance(window, (int, float)) and not isinstance(window, bool):
		window = f'{window:g}s'
	if not isinstance(window, str) or not _DURATION.match(window):
		raise ValueError(f'changeWindow is {window!r}; write a duration such as 1m or 30s')
	staleAfter = props['staleAfter']
	if staleAfter is not None and (not isinstance(staleAfter, str) or not _DURATION.match(staleAfter)):
		raise ValueError(f'staleAfter is {staleAfter!r}; write a duration such as 15m (null turns it off)')
	transition = props['transition']
	if isinstance(transition, (int, float)) and not isinstance(transition, bool):
		transition = f'{transition:g}s'
	if not isinstance(transition, str) or not _DURATION.match(transition):
		raise ValueError(f'transition is {transition!r}; write a duration such as 350ms or 0')
	title = props['title']
	if title is not None:
		title = _text(title, 'title')
	otherLabel = _text(props['otherLabel'], 'otherLabel')
	barRadius = _oneOf(props['barRadius'], 'barRadius', _CAPS)

	props = {**props, 'title': title, 'changeWindow': window, 'staleAfter': staleAfter, 'transition': transition,
			 'otherLabel': otherLabel, 'barRadius': barRadius, 'scale': scale}

	labelKeyOf = None
	rowList: List[dict] = []
	if prefix is not None:
		keys = [slot(prefix, n, 'cpu') for n in range(1, slots + 1)]
		for n in range(1, slots + 1):
			rowList.append({
				'label': '', 'key': keys[n - 1],
				'_when': slot(prefix, n, 'name'),
				'_labelKey': slot(prefix, n, 'name'),
			})
	else:
		keys = [row['key'] for row in rows]
		rowList = [{**row} for row in rows]

	items: List[dict] = []
	for row in rowList:
		grid = _row(props, row, size, keys, labelKey=row.get('_labelKey'))
		if row.get('_when'):
			grid['when'] = row['_when']
		items.append(grid)

	if props['other']:
		if prefix is not None:
			hiddenKeys = [slot(prefix, n, 'cpu') for n in range(limit + 1, slots + 1)]
		else:
			hiddenKeys = [row['key'] for row in rows[limit:]]
		if hiddenKeys:
			total = _sumExpression(hiddenKeys)
			othersRow = {'label': otherLabel, 'key': total}
			grid = _row(props, othersRow, size, keys, sortOther=True)
			items.append(grid)

	body = {
		'type': 'sorted-stack', 'direction': 'Vertical', 'spacing': props['spacing'],
		'order': order, 'limit': limit, 'scale': scale,
		'stale-after': staleAfter, 'transition': transition,
		'items': items,
	}
	framed = _frame(props, body)
	if props['title'] is None:
		# No header: the stack itself carries the card padding.
		framed['padding'] = props['padding']
		return framed
	framed['padding'] = props['padding']
	return framed
