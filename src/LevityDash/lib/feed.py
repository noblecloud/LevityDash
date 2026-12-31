"""`preset: feed`: a short list of things with a title, a second line, a time and a small mark.

A plugin publishes one numbered slot per item (`<prefix>.1.title`, `.detail`, `.time`, `.kind`, `.url`)
plus `<prefix>.count`. This preset expands the slots `1..rows` into aligned rows and hides the rows past
the count. It is a built preset (the item is made in code because the number of rows follows `rows`), so
it goes through the same `preset:` / `props:` path as a file preset and saves back in the short form.

	- preset: feed
	  geometry: {x: 4%, y: 8%, width: 44%, height: 60%}
	  props:
	    prefix: queue            # reads queue.N.title, .detail, .time, .kind and queue.count
	    rows: 6                  # most rows drawn at once
	    title: Build queue
	    time: ago                # ago | clock | until | none
	    mark: kind               # a dot on rows whose kind slot is set, or none
	    more: true               # a "+N more" row when count > rows
	    cycle: 8s                # optional: page through the band when count > rows

Slot keys are spelled in one place, `slot()` (and `count()` for the list's total), so a real list
value later changes only those readers. Rows past `rows` are not built in step 1; the preset first path
reads the first `rows` slots and says how many more there are.

The card switches between three states: the rows (`count > 0`), one muted line (`count == 0`, or
nothing at all with `hide-when-empty`), and a loading placeholder while `count` is missing (never
loaded, which is not the same as empty). Each row hides itself when the count leaves it out or its
title slot is cleared.
"""
import re
from typing import Any, Dict, List

__all__ = ['build', 'PROPS', 'NAME', 'slot', 'count']

NAME = 'feed'

#: property name -> (default, doc). The order is the order of the Studio's property list.
PROPS: Dict[str, tuple] = {
	'prefix': ('feed', 'The slot prefix: reads <prefix>.1.title, .detail, .time, .kind, .url and <prefix>.count'),
	'rows': (None, 'Most rows drawn at once: slots 1..rows are read. Unset is 6 up close and 4 across the room'),
	'title': (None, 'The card title; null for no header'),
	'time': ('ago', 'How the time slot is written: ago, until, clock or none'),
	'timeFormat': ('%-I:%M', 'strftime format of the time column when time is clock'),
	'mark': ('kind', 'kind puts a small accent dot on rows whose kind slot is set; none leaves the mark out'),
	'more': (True, 'Show a "+N more" row when count is more than rows'),
	'cycle': (None, 'When count is more than rows, step through pages with a band this often (8s); null never cycles'),
	'empty': ('Nothing new', 'The muted line shown when count is 0'),
	'hide-when-empty': (False, 'Hide the card\'s content when count is 0; a card that has not loaded still shows its placeholder'),
	'stale-after': (None, 'Reserved: how long without a publish counts as stale (default 3x the plugin interval). The rows dim on their own with the app\'s staleness rule; a title-bar age needs a publish time, which a preset cannot read yet'),
	'size': ('close', 'close (6-10 rows with detail and time) or room (3-4 big title-only rows)'),
	'spacing': ('1.5%', 'Space between rows, as a share of the card'),
	'padding': ('$space_3', 'Padding between the card edge and its content'),
	'titleHeight': ('0.55cm', 'Height of the card header title'),
	'titleGroup': ('global.title', 'Size group of the row titles across the room; the default spans the whole dashboard'),
	'titleColor': ('$muted', 'Colour of the card title'),
	'rowColor': ('$text', 'Colour of row titles'),
	'detailColor': ('$muted', 'Colour of the detail line'),
	'timeColor': ('$faint', 'Colour of the time column'),
	'markColor': ('$accent', 'Colour of the mark'),
	'titleFont': ('$display', 'Font of the card title and row titles'),
	'detailFont': ('$body', 'Font of the detail line and the time'),
}

_PREFIX = re.compile(r'^[\w-]+(?:\.[\w-]+)*$')
_TIME = ('ago', 'until', 'clock', 'none')
_MARK = ('kind', 'none')
_SIZE = ('close', 'room')
_DURATION = re.compile(r'^\s*(?:\d+(?:\.\d+)?)\s*(?:ms|s|m|h)?\s*$')
_MAX_ROWS = 20


def slot(prefix: str, n: int, field: str) -> str:
	"""The key of one slot field: `<prefix>.<n>.<field>`. The one place slot keys are spelled."""
	return f'{prefix}.{n}.{field}'


def count(prefix: str) -> str:
	"""The key holding how many slots the source fills: `<prefix>.count`. The one place its spelling lives."""
	return f'{prefix}.count'


def _text(value: Any, what: str) -> str:
	if not isinstance(value, str) or not value.strip():
		raise ValueError(f'{what} must be text, not {value!r}')
	return value.strip()


def _number(value: Any, what: str, low: int, high: int) -> int:
	if isinstance(value, bool) or not isinstance(value, (int, float)) or int(value) != value:
		raise ValueError(f'{what} must be a whole number, not {value!r}')
	if not low <= value <= high:
		raise ValueError(f'{what} is {value:g}; it must be from {low} to {high}')
	return int(value)


def _one_of(value: Any, what: str, choices: tuple) -> str:
	if not isinstance(value, str) or value not in choices:
		raise ValueError(f'{what} is {value!r}; it is {", ".join(choices[:-1])} or {choices[-1]}')
	return value


def _value_label(key: str, *, color: str, font: str, alignment: str, grid: dict, fmt: str | None = None,
		hint: str | None = None, text_height: str | None = None, group: str | None = None) -> dict:
	"""One `realtime.text` with no title and no unit, placed in a grid cell."""
	label: Dict[str, Any] = {'alignment': alignment, 'color': color, 'font': font}
	if text_height:
		label['text-height'] = text_height
	if group:
		label['matchingGroup'] = {'group': group, 'matchAll': True}
	display: Dict[str, Any] = {'unitPosition': 'Hidden', 'valueLabel': label}
	if fmt is not None:
		display['format'] = fmt
	if hint is not None:
		display['format-hint'] = hint
	return {'type': 'realtime.text', 'key': key, 'title': False, 'display': display, 'grid': grid}


def _grid_columns(size: str, mark: bool, time: str) -> List[str]:
	columns: List[str] = []
	if mark:
		columns.append('3.5%')
	columns.append('1fr')
	if size == 'close' and time != 'none':
		columns.append('auto')
	return columns


def _row(props: Dict[str, Any], n: int, size: str, columns: List[str], time_format: str | None) -> dict:
	"""One row: dot, title (and detail up close), and the time column."""
	prefix = props['prefix']
	mark = props['mark'] == 'kind'
	time = props['time']
	title_col = 2 if mark else 1
	tracks = ['1.35fr', '1fr'] if size == 'close' else ['1fr']
	items: List[dict] = []
	if mark:
		# A dot for a row whose kind slot has a value, in the title line's cell. The text height
		# keeps it a mark rather than a letter filling the cell.
		items.append({
			'type': 'text', 'text': '•', 'color': props['markColor'], 'alignment': 'CenterLeft',
			'text-height': '32%', 'when': slot(prefix, n, 'kind'),
			'grid': {'column': 1, 'row': 1},
		})
	items.append(_value_label(
		slot(prefix, n, 'title'), color=props['rowColor'], font=props['titleFont'], alignment='CenterLeft',
		grid={'column': title_col, 'row': 1}, text_height='70%',
		group=props['titleGroup'] if size == 'room' else None,
	))
	if size == 'close':
		items.append(_value_label(
			slot(prefix, n, 'detail'), color=props['detailColor'], font=props['detailFont'],
			alignment='CenterLeft', grid={'column': title_col, 'row': 2}, text_height='58%',
		))
		if time != 'none':
			time_col = len(columns)
			hint = '00:00' if time == 'clock' else '00 mins ago'
			items.append(_value_label(
				slot(prefix, n, 'time'), color=props['timeColor'], font=props['detailFont'],
				alignment='CenterRight', grid={'column': time_col, 'row': 1},
				fmt=time_format, hint=hint, text_height='46%',
			))
	when = f'{count(prefix)} >= {n} and {slot(prefix, n, "title")}'
	return {
		'type': 'grid', 'when': when,
		'grid': {'columns': columns, 'rows': tracks, 'gap': [0, 0]},
		'items': items,
	}


def _more(props: Dict[str, Any], rows: int, columns: List[str], tracks: List[str]) -> dict:
	"""The `+N more` row; N is `count - rows`, and it is only shown when count > rows."""
	prefix = props['prefix']
	title_col = 2 if props['mark'] == 'kind' else 1
	item = {
		'type': 'realtime.text', 'key': f'{count(prefix)} - {rows}', 'title': False,
		'grid': {'column': title_col, 'row': 1, 'row-span': len(tracks)},
		'display': {
			'format': '+', 'unit-string': ' more', 'unitPosition': 'Inline',
			'valueLabel': {
				'alignment': 'CenterLeft', 'color': props['detailColor'], 'font': props['detailFont'],
				'text-height': '25%',
			},
		},
	}
	return {
		'type': 'grid', 'when': f'{count(prefix)} > {rows}',
		'grid': {'columns': columns, 'rows': tracks, 'gap': [0, 0]},
		'items': [item],
	}


def _frame(props: Dict[str, Any], body: dict) -> dict:
	"""The card body with an optional header line above it. The header is a stack row of `titleHeight`."""
	if props['title'] is None:
		return {'type': 'group', 'items': [body]}
	return {
		'type': 'stack', 'direction': 'Vertical', 'spacing': '$space_1',
		'items': [
			{'type': 'text', 'text': props['title'], 'size': props['titleHeight'],
			 'color': props['titleColor'], 'font': props['titleFont'], 'alignment': 'CenterLeft'},
			{**body, 'flex': {'grow': 1}},
		],
	}


def build(props: Dict[str, Any]) -> dict:
	size = _one_of(props['size'], 'size', _SIZE)
	prefix = props['prefix']
	if not isinstance(prefix, str) or not _PREFIX.match(prefix.strip()):
		raise ValueError(f'prefix is {prefix!r}; it is a key prefix such as queue or feed.news')
	prefix = prefix.strip()
	rows = props['rows']
	if rows is None:
		rows = 4 if size == 'room' else 6
	rows = _number(rows, 'rows', 1, _MAX_ROWS)
	if size == 'room' and rows > 4:
		raise ValueError(f'size room shows at most 4 rows, not {rows}; use size: close for a longer list')
	time = _one_of(props['time'], 'time', _TIME)
	mark = _one_of(props['mark'], 'mark', _MARK)
	if not isinstance(props['more'], bool):
		raise ValueError(f'more must be true or false, not {props["more"]!r}')
	if not isinstance(props['hide-when-empty'], bool):
		raise ValueError(f'hide-when-empty must be true or false, not {props["hide-when-empty"]!r}')
	cycle = props['cycle']
	if cycle is not None:
		if isinstance(cycle, (int, float)) and not isinstance(cycle, bool):
			cycle = f'{cycle:g}s'
		if not isinstance(cycle, str) or not _DURATION.match(cycle):
			raise ValueError(f'cycle is {cycle!r}; write a duration such as 8s (null for none)')
	stale_after = props['stale-after']
	if stale_after is not None and (not isinstance(stale_after, str) or not _DURATION.match(stale_after)):
		raise ValueError(f'stale-after is {stale_after!r}; write a duration such as 90s (null for the default)')
	empty = props['empty']
	if not isinstance(empty, str):
		raise ValueError(f'empty must be text, not {empty!r}')
	time_format: str | None = None
	if time == 'clock':
		time_format = _text(props['timeFormat'], 'timeFormat')
	elif time != 'none':
		time_format = time

	columns = _grid_columns(size, mark == 'kind', time)
	tracks = ['1.35fr', '1fr'] if size == 'close' else ['1fr']
	rows_items = [_row(props, n, size, columns, time_format) for n in range(1, rows + 1)]
	more_items: List[dict] = [_more(props, rows, columns, tracks)] if props['more'] else []

	count_key = count(prefix)
	if cycle is not None:
		loaded_body: dict = {
			'type': 'switch',
			'items': [
				{
					'type': 'band', 'when': f'{count_key} > {rows}', 'mode': 'step', 'direction': 'up',
					'visible': rows, 'dwell': cycle, 'transition': '600ms', 'step': 'page', 'gap': props['spacing'],
					'items': [*rows_items, *more_items],
				},
				{'type': 'stack', 'direction': 'Vertical', 'spacing': props['spacing'], 'items': rows_items},
			],
		}
	else:
		loaded_body = {'type': 'stack', 'direction': 'Vertical', 'spacing': props['spacing'], 'items': [*rows_items, *more_items]}

	loaded = _frame(props, loaded_body)
	loaded['when'] = f'{count_key} > 0'
	if props['hide-when-empty']:
		empty_frame: dict = {'type': 'group', 'when': f'{count_key} == 0', 'items': []}
	else:
		empty_frame = _frame(props, {'type': 'group', 'items': [
			{'type': 'text', 'text': empty, 'color': props['detailColor'], 'font': props['detailFont'],
			 'alignment': 'Center', 'text-height': '0.45cm'},
		]})
		empty_frame['when'] = f'{count_key} == 0'
	# Never loaded: `count` has no value. Showing a realtime.text bound to it draws the theme's placeholder
	# glyph, which is the same ellipsis a missing reading gets, rather than the empty line. The child has no
	# `when:` and is last, so it is the switch's default (a missing value makes both comparisons false).
	loading = _frame(props, {'type': 'group', 'items': [{
		'type': 'realtime.text', 'key': count_key, 'title': False,
		'display': {'unitPosition': 'Hidden', 'valueLabel': {
			'alignment': 'Center', 'color': props['timeColor'], 'font': props['detailFont'], 'text-height': '0.7cm',
		}},
	}]})
	return {
		'type': 'stack', 'direction': 'Vertical', 'spacing': 0, 'padding': props['padding'],
		'items': [{'type': 'switch', 'items': [loaded, empty_frame, loading]}],
	}
