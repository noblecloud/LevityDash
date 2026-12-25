"""Dev-only: the maths of moving a board's pieces by hand: free placement, times of day, what changed. Qt-free."""
import copy
import re
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

import yaml

from LevityDash.devtools import _studio_preset as model

#: A rectangle as (x, y, width, height).
Rect = Tuple[float, float, float, float]

#: The day the home board is previewed on, and the times offered above the stage.
HOME_DATE = (2026, 12, 24)
TIMES = ('1:00 pm', '2:47 pm', '10:00 am', '12:58 pm')
#: One time with a one-digit hour and one with two: a `format-hint` list sizes them differently.
HINT_TIMES = ('2:47 pm', '12:58 pm')

#: What only means something inside a stack, on the stack itself and on the items in it.
STACK_KEYS = ('direction', 'spacing', 'gap', 'padding', 'flex')
CHILD_KEYS = ('flex', 'align-to')


def pct(value: float) -> str:
	"""A share of the parent with two decimals, one when the second is 0 (`37.0%`, `37.05%`)."""
	text = f'{value:.2f}'
	return (text[:-1] if text.endswith('0') else text) + '%'


def parseTime(text: str) -> Optional[datetime]:
	"""`2:47 pm`, `14:47` or `12:58pm` on the home board's date, in local time; None when it is not a time."""
	m = re.fullmatch(r'\s*(\d{1,2})(?::(\d\d))?\s*([ap])?\.?m?\.?\s*', text.lower())
	if not m:
		return None
	hour, minute, half = int(m[1]), int(m[2] or 0), m[3]
	if half:
		if not 1 <= hour <= 12:
			return None
		hour = hour % 12 + (12 if half == 'p' else 0)
	if hour > 23 or minute > 59:
		return None
	return datetime(*HOME_DATE, hour, minute).astimezone()


def outerStack(piece: model.Piece, path: tuple) -> Optional[tuple]:
	"""The outermost stack that is `path` or holds it."""
	for n in range(len(path) + 1):
		node = piece.node(path[:n])
		if node is not None and str(node.get('type')) == 'stack':
			return path[:n]
	return None


def stacksUnder(piece: model.Piece, path: tuple) -> List[tuple]:
	"""The outermost stacks at or under `path`."""
	found: List[tuple] = []
	for p, node in piece.walk():
		if p[:len(path)] == path and str(node.get('type')) == 'stack' and not any(p[:len(f)] == f for f in found):
			found.append(p)
	return found


def leaves(piece: model.Piece, path: tuple) -> List[tuple]:
	"""The items a stack and the stacks nested in it hold, in order."""
	out: List[tuple] = []
	for i, kid in enumerate((piece.node(path) or {}).get(model.ITEMS_KEY) or []):
		at = path + (i,)
		if isinstance(kid, dict) and str(kid.get('type')) == 'stack':
			out += leaves(piece, at)
		else:
			out.append(at)
	return out


def flatten(piece: model.Piece, path: tuple, rects: Dict[tuple, Rect]) -> Dict[tuple, tuple]:
	"""Turn the stack at `path` into a group whose items are all its leaves, each placed where `rects` has it.

	Returns old path -> new path for the leaves. Raises ValueError when an item is shorthand or has no rectangle.
	"""
	found = leaves(piece, path)
	outer = rects.get(path)
	if not found or outer is None or outer[2] <= 0 or outer[3] <= 0:
		raise ValueError('This stack is not on the stage')
	items, moved = [], {}
	for n, at in enumerate(found):
		node, r = piece.raw(at), rects.get(at)
		if not isinstance(node, dict) or model.opaque(node) or r is None:
			raise ValueError('The stack holds shorthand items; write them out first')
		item = {k: copy.deepcopy(v) for k, v in node.items() if k not in CHILD_KEYS}
		item['geometry'] = {
			'x': pct((r[0] - outer[0]) / outer[2] * 100), 'y': pct((r[1] - outer[1]) / outer[3] * 100),
			'width': pct(r[2] / outer[2] * 100), 'height': pct(r[3] / outer[3] * 100),
		}
		items.append(item)
		moved[at] = path + (n,)
	node = piece.node(path)
	parent = piece.node(path[:-1]) if path else None
	placed = parent is not None and str(parent.get('type')) == 'stack'
	for key in STACK_KEYS:
		if not (key == 'flex' and placed):
			node.pop(key, None)
	node['type'] = 'group'
	node[model.ITEMS_KEY] = items
	return moved


def signature(node: dict) -> str:
	"""What an item is, however it is placed: its name, else its format, key or type."""
	return str(node.get('name') or node.get('format') or node.get('key') or node.get('text') or node.get('type') or 'item')


def signed(piece: model.Piece) -> Dict[str, Tuple[tuple, dict]]:
	out: Dict[str, Tuple[tuple, dict]] = {}
	for path, node in piece.walk():
		base = name = signature(node) if path else 'dashboard'
		n = 2
		while name in out:
			name, n = f'{base} #{n}', n + 1
		out[name] = (path, node)
	return out


def flat(node: dict, prefix: str = '') -> Dict[str, Any]:
	out: Dict[str, Any] = {}
	for k, v in node.items():
		if not prefix and k == model.ITEMS_KEY:
			continue
		if isinstance(v, dict):
			out.update(flat(v, f'{prefix}{k}.'))
		else:
			out[prefix + str(k)] = v
	return out


Ink = Dict[tuple, Rect]


def changes(old: model.Piece, new: model.Piece, oldInk: Ink, newInk: Ink) -> str:
	"""Only what differs: per item its name and path, ink boxes in board px and changed keys, then the YAML of each."""
	before, after = signed(old), signed(new)

	def box(ink: Ink, path: Optional[tuple]) -> str:
		r = ink.get(path)
		return 'none' if r is None else f'x {r[0]:.1f}, y {r[1]:.1f}, {r[2]:.1f} x {r[3]:.1f}'

	lines, changed = [], []
	for name in list(before) + [n for n in after if n not in before]:
		a, b = before.get(name), after.get(name)
		fa, fb = flat(a[1]) if a else {}, flat(b[1]) if b else {}
		keys = [k for k in {**fa, **fb} if fa.get(k) != fb.get(k)]
		pa, pb = a[0] if a else None, b[0] if b else None
		ra, rb = oldInk.get(pa), newInk.get(pb)
		shifted = bool(ra and rb) and any(abs(x - y) > 1 for x, y in zip(ra, rb))
		if not keys and not shifted:
			continue
		lines.append(f'{name}  (path {"/".join(map(str, pb if b else pa))})' + ('' if a else '  added') + ('' if b else '  removed'))
		lines.append(f'  ink before: {box(oldInk, pa)}')
		lines.append(f'  ink after:  {box(newInk, pb)}')
		for k in keys:
			lines.append(f'  {k}: {fa.get(k, "(unset)")} -> {fb.get(k, "(unset)")}')
		if keys and b:
			changed.append((name, b))
	if not lines:
		return 'Nothing changed.'
	# A changed container is printed whole, so what is inside it is not printed a second time.
	tops = [(n, node) for n, (p, node) in changed if not any(q != p and p[:len(q)] == q for _, (q, _n) in changed)]
	for name, node in tops:
		lines.append(f'\n# {name}')
		lines.append(yaml.safe_dump([node], sort_keys=False, allow_unicode=True, width=120).rstrip())
	return '\n'.join(lines)
