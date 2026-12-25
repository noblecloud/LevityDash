"""Dev-only: the maths of moving a board's pieces by hand: free placement, times of day, what changed. Qt-free."""
import copy
import re
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

import yaml

from LevityDash.devtools import _studio_preset as model
from LevityDash.lib.ui.text_effect import ICON_KINDS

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
	"""Turn the stack at `path` into a group whose items are all its leaves, each placed where `rects` has it. A stack in a
	`clock` gives its leaves to the clock itself: only a clock and a stack in one can hold a bare `format:` item.

	Returns old path -> new path for the leaves. Raises ValueError when an item is shorthand or has no rectangle.
	"""
	found = leaves(piece, path)
	parent = piece.node(path[:-1]) if path else None
	spliced = parent is not None and str(parent.get('type')) == 'clock'
	outer = rects.get(path[:-1] if spliced else path)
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
		moved[at] = path[:-1] + (path[-1] + n,) if spliced else path + (n,)
	if spliced:
		parent[model.ITEMS_KEY][path[-1]:path[-1] + 1] = items
		return moved
	node = piece.node(path)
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


def changedPaths(old: model.Piece, new: model.Piece) -> List[tuple]:
	"""The items of `new` that are not in `old`, or not the same there."""
	before = signed(old)
	return [path for name, (path, node) in signed(new).items() if path and (name not in before or flat(before[name][1]) != flat(node))]


def changes(old: model.Piece, new: model.Piece, ink: Ink) -> str:
	"""Only what differs: per item its name and path, where its ink is (board px) and the changed keys, then the YAML of each."""
	before, after = signed(old), signed(new)

	lines, changed = [], []
	for name in list(before) + [n for n in after if n not in before]:
		a, b = before.get(name), after.get(name)
		fa, fb = flat(a[1]) if a else {}, flat(b[1]) if b else {}
		keys = [k for k in {**fa, **fb} if fa.get(k) != fb.get(k)]
		pa, pb = a[0] if a else None, b[0] if b else None
		if not keys:
			continue
		lines.append(f'{name}  (path {"/".join(map(str, pb if b else pa))})' + ('' if a else '  added') + ('' if b else '  removed'))
		if (box := ink.get(pb)) is not None:
			lines.append('  ink: x {:.1f}, y {:.1f}, {:.1f} x {:.1f}'.format(*box))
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


#: The realistic moon's settings: (standard, least, most). See docs/config/dashboard/moon.md.
MOON_SLIDERS = {
	'brightness': (1.0, 0.5, 1.5), 'contrast': (1.0, 0.5, 1.8), 'warmth': (0.0, -1.0, 1.0), 'softness': (1.5, 0.0, 2.0),
	'fade': (0.7, 0.2, 1.5), 'earthshine': (1.0, 0.0, 3.0), 'detail': (1.0, 0.0, 2.0),
}
#: The weather icon joined to a goo clock, in shares of the digits' height: (standard, least, most).
ICON_SLIDERS = {'size': (0.64, 0.3, 1.2), 'gap': (0.075, 0.0, 0.3), 'neck': (0.10, 0.02, 0.3)}
#: Settings a live item takes without the dashboard being loaded again: the key in the file, the item's attribute.
LIVE = {**{name: name for name in MOON_SLIDERS}, 'text-effect': 'textEffect'}


def liveOnly(before: list, after: list) -> Optional[Dict[str, dict]]:
	"""What changed per item name, when it is only `geometry` and `LIVE` settings; None when anything else did."""
	moved: Dict[str, dict] = {}

	def live(key: str, a: dict, b: dict) -> bool:
		if 'name' not in b or key not in b:
			return False
		if key == 'geometry':
			return isinstance(a.get(key), dict) and isinstance(b[key], dict) and a[key].keys() == b[key].keys()
		return key in LIVE and (key in a or b.get('type') == 'moon')

	def same(a, b) -> bool:
		if isinstance(a, list) and isinstance(b, list):
			return len(a) == len(b) and all(map(same, a, b))
		if not (isinstance(a, dict) and isinstance(b, dict)):
			return a == b
		if a.get('name') != b.get('name'):
			return False
		for key in {**a, **b}:
			if key == 'items':
				if not same(a.get(key), b.get(key)):
					return False
			elif key not in a or key not in b or a[key] != b[key]:
				if not live(key, a, b):
					return False
				moved.setdefault(b['name'], {})[key] = b[key]
		return True

	return moved if same(before, after) else None


def followNames(root: dict, known: Dict[str, List[tuple]], names: Dict[str, tuple]) -> None:
	"""The preview gives every item a temporary name; point each `align-to` at the temporary name of the item it means:
	of those with that name, the one nearest in the tree. `known` has the paths of each written name."""
	temporary = {path: name for name, path in names.items()}

	def near(path: tuple, other: tuple) -> int:
		return next((i for i, (a, b) in enumerate(zip(path, other)) if a != b), min(len(path), len(other)))

	def walk(node: dict, path: tuple):
		spec = node.get('align-to')
		to = spec if isinstance(spec, str) else spec.get('to') if isinstance(spec, dict) else None
		if to in known:
			name = temporary[max(known[to], key=lambda p: near(path, p))]
			node['align-to'] = name if isinstance(spec, str) else {**spec, 'to': name}
		for i, kid in enumerate(node.get('items') or []):
			if isinstance(kid, dict):
				walk(kid, path + (i,))

	walk(root, ())



def carried(boxes: Dict[tuple, Any], path: tuple, moved: Dict[tuple, tuple]) -> Dict[tuple, Any]:
	"""`boxes` by path after `flatten` freed the stack at `path`: its leaves under their new paths, later siblings moved along."""
	spliced = all(len(new) == len(path) for new in moved.values())
	out = {}
	for p, box in boxes.items():
		if p in moved:
			out[moved[p]] = box
		elif p == path and not spliced or p[:len(path)] != path:
			if spliced and p[:len(path) - 1] == path[:-1] and len(p) >= len(path) and p[len(path) - 1] > path[-1]:
				p = path[:-1] + (p[len(path) - 1] + len(moved) - 1,) + p[len(path):]
			out[p] = box
	return out
