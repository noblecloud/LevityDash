"""Dev-only: the preset the Studio builder edits. Qt-free.

The format and its rules are `LevityDash.lib.presets`: a preset file holds `props:` (a bare default, or
`{default, type, min, max, doc}`) and a `template:` item whose strings name a property as `$name`; a
dashboard uses it as `preset: name`, `props:` with the values that differ, and any other field of the
item. This module does not define the format. It holds a preset the way an editor needs it (a list of
properties, a tree with paths), builds the library's `Preset` from it to expand and check, and writes it
back in the library's own shape.

Property types are the library's: `number`, `size`, `text`, `key`, `color`, `bool`; a property with no
`type` is `any` here (a list or mapping, such as zones).
"""
import copy
import re
from dataclasses import dataclass, field
from typing import Any, Dict, Iterator, List, Optional, Tuple

from LevityDash.lib import presets as lib
from LevityDash.lib.variables import substitute

PRESET_KEY = lib.PRESET
PROPS_KEY = lib.PROPS
TEMPLATE_KEY = lib.TEMPLATE
ITEMS_KEY = 'items'
#: The item types that lay out other items.
CONTAINER_TYPES = ('group', 'stack', 'grid', 'value-stack', 'titled-group', 'switch', 'spotlight', 'band', 'slab-wall', 'slab')

TYPES = ('number', 'size', 'text', 'key', 'color', 'bool', 'any')

_REF = re.compile(r'\$\{([A-Za-z_][\w-]*)\}|\$([A-Za-z_]\w*)')
_SIZE = re.compile(r'^\s*-?\d+(?:\.\d+)?\s*(%|px|mm|cm|in)\s*$')
_COLOR = re.compile(r'^#[0-9a-fA-F]{3,8}$')

#: A path is a tuple of child indexes from the template's root item. The root is `()`.
Path = Tuple[int, ...]


@dataclass
class PropSpec:
	"""One property a preset declares."""
	name: str
	type: str = 'text'
	default: Any = ''
	lo: Optional[float] = None
	hi: Optional[float] = None
	doc: str = ''

	def asData(self) -> Any:
		"""The library's shape: a bare default for an untyped property with nothing else, else a full declaration."""
		if self.type == 'any' and not (self.doc or self.lo is not None or self.hi is not None):
			return copy.deepcopy(self.default)
		out: Dict[str, Any] = {'default': copy.deepcopy(self.default)}
		if self.type != 'any':
			out['type'] = self.type
		if self.lo is not None:
			out['min'] = self.lo
		if self.hi is not None:
			out['max'] = self.hi
		if self.doc:
			out['doc'] = self.doc
		return out

	def kind(self) -> str:
		"""The kind of editor: the declared type, or the one the default suggests when there is none."""
		return self.type if self.type != 'any' else inferType(self.default)


def inferType(value: Any) -> str:
	if isinstance(value, bool):
		return 'bool'
	if isinstance(value, (int, float)):
		return 'number'
	if isinstance(value, str):
		if _SIZE.match(value):
			return 'size'
		if _COLOR.match(value):
			return 'color'
		return 'text'
	return 'any'


def specFrom(prop: 'lib.Prop') -> PropSpec:
	return PropSpec(prop.name, prop.type or 'any', copy.deepcopy(prop.default), prop.min, prop.max, prop.doc)


def refs(node: Any) -> Iterator[str]:
	"""Every property name `$name` or `${name}` the node mentions."""
	if isinstance(node, dict):
		for v in node.values():
			yield from refs(v)
	elif isinstance(node, list):
		for v in node:
			yield from refs(v)
	elif isinstance(node, str):
		for m in _REF.finditer(node):
			yield m.group(1) or m.group(2)


def wholeRef(value: Any) -> Optional[str]:
	"""`name` when `value` is exactly `$name`, else None."""
	if isinstance(value, str):
		m = _REF.fullmatch(value.strip())
		if m:
			return m.group(1) or m.group(2)
	return None


def _without(node: Any, base: Any) -> Any:
	"""`node` minus every leaf equal to the same leaf in `base`. Lists compare whole."""
	if isinstance(node, dict) and isinstance(base, dict):
		out = {}
		for k, v in node.items():
			kept = _without(v, base[k]) if k in base else v
			if kept != {}:
				out[k] = copy.deepcopy(kept)
		return out
	return {} if node == base else copy.deepcopy(node)


#: First keys that make a one-key item a shorthand a stack reads (`spacer: {…}`, `{type}: {…}`); a dotted data key does too.
SHORT_TYPES = ('spacer', 'group', 'stack', 'grid', 'value-stack', 'titled-group', 'switch', 'spotlight', 'band', 'text', 'label', 'graph', 'mini-graph', 'polar', 'clock', 'moon',
               'slab-wall', 'slab', 'tick-ring', 'dial', 'lamp-scale', 'tape', 'trend-word', 'sun-arc', 'minute-ticks', 'outlook', 'week-range', 'rain-wave', 'wind-lines', 'forecast-phrase', 'sky-picture', 'liquid-clock')


def holds(item: Any) -> bool:
	"""Whether `item` can have items inside it."""
	return isinstance(item, dict) and not opaque(item) and (ITEMS_KEY in item or str(item.get('type')) in CONTAINER_TYPES)


def opaque(item: Any) -> bool:
	"""An item the editor keeps as written: a bare key (`- environment.wind.speed`) or a stack's one-key shorthand
	(`- environment.temperature.dewpoint: {…}`, `- spacer: {size: 2mm}`). A stack reads them with its own rules (default type,
	direction preset), so writing them out in full would change what they draw."""
	if not isinstance(item, dict):
		return True
	if not item or 'type' in item or PRESET_KEY in item:
		return False
	first = next(iter(item))
	return isinstance(first, str) and (first in SHORT_TYPES or '.' in first) and (len(item) == 1 or item[first] is None)


@dataclass
class Piece:
	"""A preset being built: its name, declared properties and template."""
	name: str = 'new-preset'
	props: Dict[str, PropSpec] = field(default_factory=dict)
	template: Dict[str, Any] = field(default_factory=lambda: {'type': 'group', ITEMS_KEY: []})
	doc: str = ''
	#: A dashboard rather than a preset: the root's keys (`theme`, `vars`, `background`, with `items` as a placeholder in
	#: its place), or `{}` for a bare list. `None` for a preset. The template's items are the dashboard's `items`.
	root: Optional[Dict[str, Any]] = None

	# files

	@classmethod
	def fromPreset(cls, preset: 'lib.Preset') -> 'Piece':
		return cls(preset.name, {n: specFrom(p) for n, p in preset.props.items()}, copy.deepcopy(preset.template), preset.doc)

	@classmethod
	def fromText(cls, name: str, text: str) -> 'Piece':
		"""Read a preset file with the library's own parser; raises `lib.PresetError` for a file it would refuse."""
		return cls.fromPreset(lib.parse(name, text))

	@classmethod
	def fromDashboard(cls, name: str, data: Any) -> 'Piece':
		"""A dashboard file's data (a list of items, or a mapping with `items:` beside `theme`, `vars` and the like)."""
		if isinstance(data, list):
			return cls(name, {}, {'type': 'group', ITEMS_KEY: copy.deepcopy(data)}, root={})
		if isinstance(data, dict):
			items = data.get(ITEMS_KEY)
			if not isinstance(items, list):
				raise ValueError('A dashboard mapping needs an `items:` list')
			return cls(name, {}, {'type': 'group', ITEMS_KEY: copy.deepcopy(items)}, root={k: (None if k == ITEMS_KEY else copy.deepcopy(v)) for k, v in data.items()})
		raise ValueError('A dashboard is a list of items or a mapping with `items:`')

	def dashboard(self) -> Any:
		"""The file's data again: the items, under their root keys when the file had any. Only what the file said."""
		items = copy.deepcopy(self.template.get(ITEMS_KEY) or [])
		if not self.root:
			return items
		out = copy.deepcopy(self.root)
		out[ITEMS_KEY] = items
		return out

	def setRoot(self, extras: Dict[str, Any]) -> None:
		"""Replace a dashboard's root keys (everything but `items`), keeping the order the file had."""
		old = self.root or {}
		out: Dict[str, Any] = {}
		for k in old:
			if k == ITEMS_KEY or k in extras:
				out[k] = None if k == ITEMS_KEY else copy.deepcopy(extras[k])
		for k, v in extras.items():
			if k not in out and k != ITEMS_KEY:
				out[k] = copy.deepcopy(v)
		out.setdefault(ITEMS_KEY, None)
		self.root = out

	def toPreset(self) -> 'lib.Preset':
		props = {n: lib.Prop(n, copy.deepcopy(s.default), None if s.type == 'any' else s.type, s.lo, s.hi, s.doc) for n, s in self.props.items()}
		return lib.Preset(self.name, props, copy.deepcopy(self.template), doc=self.doc)

	def asData(self) -> dict:
		out: Dict[str, Any] = {}
		if self.doc:
			out['doc'] = self.doc
		out[PROPS_KEY] = {n: s.asData() for n, s in self.props.items()}
		out[TEMPLATE_KEY] = copy.deepcopy(self.template)
		return out

	def copy(self) -> 'Piece':
		return copy.deepcopy(self)

	# values

	def defaults(self) -> Dict[str, Any]:
		return {n: copy.deepcopy(s.default) for n, s in self.props.items()}

	def problems(self, given: Optional[Dict[str, Any]] = None) -> List[str]:
		"""What the library would refuse for this use: an unknown property, a wrong type, a value out of range, a loop."""
		try:
			self.toPreset().instance({k: v for k, v in (given or {}).items()})
		except lib.PresetError as e:
			return [str(e)]
		return []

	# expansion and the instance

	def expanded(self, given: Optional[Dict[str, Any]] = None) -> dict:
		"""The item a dashboard sees: the library's expansion. A use it would refuse expands with the defaults."""
		try:
			return self.toPreset().instance(given)
		except lib.PresetError:
			return self.toPreset().instance(None)

	def instance(self, given: Optional[Dict[str, Any]] = None, fields: Optional[dict] = None) -> dict:
		"""What a dashboard stores: the preset, only the properties that differ, and the fields that differ."""
		out: Dict[str, Any] = {PRESET_KEY: self.name}
		diff = {k: v for k, v in (given or {}).items() if k in self.props and v != self.props[k].default}
		if diff:
			out[PROPS_KEY] = diff
		if fields:
			out.update(_without(fields, self.expanded(given)))
		return out

	def measuredKey(self, name: str, given: Optional[Dict[str, Any]] = None) -> Optional[str]:
		"""The data key whose scale property `name` sets (`display.range.min` or `.max` on an item with a `key`), else None."""
		values = {n: s.default for n, s in self.props.items()}
		values.update(given or {})
		for _, node in self.walk():
			if any(wholeRef(getField(node, f)) == name for f in ('display.range.min', 'display.range.max')):
				key = node.get('key')
				ref = wholeRef(key)
				return str(values.get(ref)) if ref in values else (key if isinstance(key, str) and not ref else None)
		return None

	# the tree

	def raw(self, path: Path) -> Any:
		"""The item at `path` as written, whatever it is (a bare key is a string)."""
		node: Any = self.template
		for i in path:
			kids = node.get(ITEMS_KEY) if isinstance(node, dict) else None
			if not isinstance(kids, list) or not 0 <= i < len(kids):
				return None
			node = kids[i]
		return node

	def node(self, path: Path) -> Optional[dict]:
		"""The item at `path` when it is a mapping the editor can change field by field; None for a bare key or no such item."""
		node = self.raw(path)
		return node if isinstance(node, dict) else None

	def walk(self) -> Iterator[Tuple[Path, dict]]:
		def go(node, path):
			yield path, node
			for i, kid in enumerate(node.get(ITEMS_KEY) or []):
				if isinstance(kid, dict) and not opaque(kid):
					yield from go(kid, path + (i,))
		yield from go(self.template, ())

	def add(self, parent: Path, item: dict, index: Optional[int] = None) -> Path:
		node = self.node(parent)
		kids = node.setdefault(ITEMS_KEY, [])
		at = len(kids) if index is None else index
		kids.insert(at, item)
		return parent + (at,)

	def remove(self, path: Path) -> None:
		if path:
			del self.node(path[:-1])[ITEMS_KEY][path[-1]]

	def move(self, path: Path, by: int) -> Path:
		if not path:
			return path
		kids = self.node(path[:-1])[ITEMS_KEY]
		to = max(0, min(len(kids) - 1, path[-1] + by))
		kids.insert(to, kids.pop(path[-1]))
		return path[:-1] + (to,)

	def relocate(self, path: Path, parent: Path, index: Optional[int] = None) -> Optional[Path]:
		"""Move the item at `path` into the container at `parent`, at `index` (the end when None); the item's new path.

		None when it cannot go there: the root, itself or something inside it, or a parent that is not a mapping the
		editor changes. `index` counts the parent's children as they are now, so it is corrected when the item leaves
		an earlier place in the same list.
		"""
		if not path or parent[:len(path)] == path or not holds(self.node(parent)):
			return None
		item = self.raw(path)
		if item is None:
			return None
		source = self.node(path[:-1])[ITEMS_KEY]
		kids = self.node(parent).setdefault(ITEMS_KEY, [])
		at = len(kids) if index is None else max(0, min(index, len(kids)))
		if kids is source and at > path[-1]:
			at -= 1
		# The parent's own path shifts when an earlier sibling of one of its ancestors leaves: read it again afterwards.
		fixed = list(parent)
		if len(path) <= len(parent) and parent[:len(path) - 1] == path[:-1] and parent[len(path) - 1] > path[-1]:
			fixed[len(path) - 1] -= 1
		del source[path[-1]]
		self.node(tuple(fixed)).setdefault(ITEMS_KEY, []).insert(at, item)
		return tuple(fixed) + (at,)

	def duplicate(self, path: Path) -> Path:
		if not path:
			return path
		kids = self.node(path[:-1])[ITEMS_KEY]
		kids.insert(path[-1] + 1, copy.deepcopy(kids[path[-1]]))
		return path[:-1] + (path[-1] + 1,)

	#: Placement an item hands to the group wrapped around it, and gets back when that group is taken away.
	PLACEMENT = ('geometry', 'flex', 'grid', 'when')

	def wrap(self, path: Path, kind: str = 'group') -> Optional[Path]:
		"""Put the item at `path` inside a new container of type `kind`; the container's path, or None for the root or an item kept as written.

		The container takes the item's placement (`geometry`, `flex`, `grid`, `when`), so the item keeps its place on the stage and
		now fills the container.
		"""
		item = self.raw(path) if path else None
		if not isinstance(item, dict) or opaque(item):
			return None
		box: dict = {'type': kind}
		for key in self.PLACEMENT:
			if key in item:
				box[key] = item.pop(key)
		box[ITEMS_KEY] = [item]
		self.node(path[:-1])[ITEMS_KEY][path[-1]] = box
		return path

	def unwrap(self, path: Path) -> Optional[Path]:
		"""Replace the container at `path` by the items inside it, in the same place; the path of the first one.

		None when that would change what is drawn: the root, a container that is not a bare group or stack of editable
		items, or one that sets placement of its own with more than one item inside it. With one item inside, that item takes the
		container's placement back (what `wrap` did the other way).
		"""
		node = self.node(path) if path else None
		if not holds(node) or not node.get(ITEMS_KEY):
			return None
		if set(node) - {'type', ITEMS_KEY, 'name', *self.PLACEMENT} or any(opaque(k) for k in node[ITEMS_KEY]):
			return None
		placed = {k: node[k] for k in self.PLACEMENT if k in node}
		if placed:
			only = node[ITEMS_KEY][0]
			if len(node[ITEMS_KEY]) != 1 or any(k in only for k in placed):
				return None
			only.update(placed)
		kids = self.node(path[:-1])[ITEMS_KEY]
		kids[path[-1]:path[-1] + 1] = node[ITEMS_KEY]
		return path

	#: What stays on the use when an item becomes a preset: where it sits and when it shows, not what it is.
	USE_FIELDS = ('name', 'geometry', 'flex', 'grid', 'when')

	def extract(self, path: Path, name: str) -> 'Piece':
		"""Turn the item at `path` into a preset called `name`: the item takes its place as a use of it, and the new preset is returned.

		Placement (`geometry`, `flex`, `grid`, `when`, `name`) stays on the use, so the preset can sit anywhere. A property of this
		preset that the item reads becomes a property of the new one with the same default, and the use passes it through
		(`props: {x: $x}`), so the item looks as it did. A size-group scope the item names (`name@panel`) becomes a text property
		(`group`) whose default is that panel, so the preset keeps its groups where it is reused and each use names its own panel.
		"""
		if not path:
			raise ValueError('The whole template is already the preset; pick an item inside it')
		node = self.node(path)
		if node is None or opaque(node):
			raise ValueError('No such item, or a shorthand the editor keeps as written')
		if PRESET_KEY in node:
			raise ValueError('That item is already a use of a preset')
		template = copy.deepcopy(node)
		use: Dict[str, Any] = {PRESET_KEY: name}
		for key in self.USE_FIELDS:
			if key in template:
				use[key] = template.pop(key)
		used = [n for n in self.props if n in set(refs(template))]
		if used:
			use[PROPS_KEY] = {n: f'${n}' if n.isidentifier() else f'${{{n}}}' for n in used}
		props = {n: copy.deepcopy(self.props[n]) for n in used}
		for prop, scope in _scopesToProps(template, set(props) | set(self.props)).items():
			props[prop] = PropSpec(prop, 'text', scope, doc='The panel the size group is scoped to: the name of an ancestor panel (`name@panel`)')
		piece = Piece(name, props, template)
		self.node(path[:-1])[ITEMS_KEY][path[-1]] = use
		return piece

	# properties

	def uniqueName(self, wish: str) -> str:
		base = re.sub(r'[^\w-]+', '-', wish).strip('-') or 'prop'
		name, n = base, 2
		while name in self.props:
			name, n = f'{base}-{n}', n + 1
		return name

	def rename(self, old: str, new: str) -> None:
		"""Rename a property and every `$old` in the template."""
		if old == new or old not in self.props:
			return
		spec = self.props.pop(old)
		spec.name = new
		self.props[new] = spec
		self.template = _rename(self.template, old, new)

	def drop(self, name: str) -> None:
		"""Remove a property; every field that used it takes the default as a plain value."""
		spec = self.props.pop(name, None)
		if spec is not None:
			self.template = substitute(self.template, {name: spec.default})


def _rename(node: Any, old: str, new: str) -> Any:
	if isinstance(node, dict):
		return {k: _rename(v, old, new) for k, v in node.items()}
	if isinstance(node, list):
		return [_rename(v, old, new) for v in node]
	if isinstance(node, str):
		return _REF.sub(lambda m: ('${%s}' if m.group(1) else '$%s') % new if (m.group(1) or m.group(2)) == old else m.group(0), node)
	return node


def _scopesToProps(node: Any, taken: set) -> Dict[str, str]:
	"""Rewrite each size-group scope a template joins (`matchingGroup: rowTitle@temperature`) to read a property
	(`rowTitle@$group`), in place, and return the properties: name -> the scope it had. One property per distinct panel name,
	so the preset keeps its groups wherever it is used and the use says which ancestor panel holds them (as `stat-row` does)."""
	found: Dict[str, str] = {}

	def prop_for(scope: str) -> str:
		for k, v in found.items():
			if v == scope:
				return k
		base, n = 'group', 2
		name = base
		while name in taken or name in found:
			name, n = f'{base}-{n}', n + 1
		found[name] = scope
		return name

	def rewrite(group: Any) -> Any:
		if not isinstance(group, str) or '@' not in group or '$' in group:
			return group
		head, scope = group.rsplit('@', 1)
		if not scope:
			return group
		name = prop_for(scope)
		return f'{head}@${name}' if name.isidentifier() else f'{head}@${{{name}}}'

	def walk(n: Any):
		if isinstance(n, dict):
			for k, v in n.items():
				if k == 'matchingGroup':
					if isinstance(v, dict) and 'group' in v:
						v['group'] = rewrite(v['group'])
					elif isinstance(v, str):
						n[k] = rewrite(v)
				else:
					walk(v)
		elif isinstance(n, list):
			for v in n:
				walk(v)

	walk(node)
	return found


def setField(node: dict, field_: str, value: Any) -> None:
	"""Set `a.b.c` on a node, creating mappings on the way; a value of None removes the field and any mapping it empties."""
	parts = field_.split('.')
	chain = [node]
	for p in parts[:-1]:
		chain.append(chain[-1].setdefault(p, {}) if value is not None else chain[-1].get(p, {}))
	if value is None:
		chain[-1].pop(parts[-1], None)
		for p, parent, child in zip(reversed(parts[:-1]), reversed(chain[:-1]), reversed(chain[1:])):
			if child == {}:
				parent.pop(p, None)
	else:
		chain[-1][parts[-1]] = value


def getField(node: dict, field_: str, default: Any = None) -> Any:
	cur: Any = node
	for p in field_.split('.'):
		if not isinstance(cur, dict) or p not in cur:
			return default
		cur = cur[p]
	return cur
