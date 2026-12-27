"""Dev-only: the Studio builder. Compose an item from sub-items, give it properties, preview it, save it.

    poetry run python src/LevityDash/devtools/studio.py [FILE] [--scenario NAME]

The gauge editor edits one display. The builder edits a *preset*: a template of items (containers and
displays) plus the properties the template exposes. It writes the format in `_studio_preset.py`
(`props:` and `template:`) and an instance stores only what differs from the preset's defaults.

- Left: the template as a tree. Add, duplicate, delete and reorder items.
- Middle: the preview, a real dashboard drawn offscreen on the Fixture scenario's data. Click an item to select
  it; drag it, or drag a corner, to set its geometry (a share of its parent).
- Right, four tabs.
  Item: the selected item's fields. Each field has a `$` button that binds it to a preset property.
  Properties: the preset's own properties: name, type, default, limits.
  Instance: a value for every property, drawn live, and the few lines a dashboard would store.
  YAML: the preset file as saved, and what the dashboard sees once expanded.

Every number has a slider; a size has a unit selector. Text is fitted by the dashboard against its format hint,
never against the live value, so a preview with a different value changes no layout.

Like the gauge editor, this never reads or writes the real config: the dashboard it draws on is a disposable
copy of `devtools/design-seed`.
"""
import copy
import os
import re
import tempfile
import time
from pathlib import Path
from typing import Any, Callable, Dict, Iterator, List, Optional, Tuple

import yaml
from PySide6.QtCore import QPointF, QRectF, QSignalBlocker, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QIcon, QImage, QKeySequence, QPainter, QPen, QPixmap, QShortcut
from PySide6.QtWidgets import (
	QAbstractItemView, QApplication, QCheckBox, QComboBox, QFileDialog, QFrame, QHBoxLayout, QInputDialog, QLabel, QLineEdit, QMenu,
	QPlainTextEdit, QPushButton, QScrollArea, QSplitter, QTabWidget, QToolButton, QTreeWidget, QTreeWidgetItem,
	QVBoxLayout, QWidget,
)

from LevityDash.devtools import _studio_editors as editors
from LevityDash.devtools import _studio_graph as graphs
from LevityDash.devtools import _studio_groups as groups
from LevityDash.devtools._studio_groups_tab import GroupsTab
from LevityDash.devtools._studio_keys_tab import KEY_MIME, KeysTab
from LevityDash.devtools import _yamlpatch as yamlpatch
from LevityDash.lib.ui.colors import theme
from LevityDash.devtools import _studio_layout as layout
from LevityDash.lib import presets as lib
from LevityDash.devtools import _studio_layers as layers
from LevityDash.devtools import _studio_pieces as pieces
from LevityDash.devtools import _studio_preset as model
from LevityDash.devtools import _studio_state as state
from LevityDash.devtools._studio_stage import presetForKey
from LevityDash.devtools._studio_chrome import THEMES, themePalette, themeSheet
from LevityDash.devtools._studio_themes import ThemePicker
from LevityDash.devtools._studio_widgets import Section, UndoKeys

Editor = editors.Editor
REPO = Path(__file__).resolve().parents[3]

CONTAINERS = list(model.CONTAINER_TYPES)
DISPLAYS = ['realtime.text', 'realtime.gauge', 'realtime.bar', 'text', 'label', 'graph', 'mini-graph', 'polar', 'clock', 'moon',
            'tick-ring', 'dial', 'lamp-scale', 'tape', 'trend-word', 'sun-arc', 'minute-ticks', 'outlook', 'week-range', 'rain-wave', 'wind-lines', 'forecast-phrase', 'sky-picture', 'liquid-clock', 'spacer']
LAYOUT_PARENTS = ('stack', 'value-stack', 'grid', 'switch', 'spotlight', 'band')
STAGES = {'Card 640x400': (640, 400), 'Wide 960x400': (960, 400), 'Tall 400x640': (400, 640), 'Dashboard 1280x800': (1280, 800), 'Dashboard 1440x900': (1440, 900)}
SETTLE_MS = 350
#: The preview is rendered at this scale, to stay sharp when zoomed.
RENDER_SCALE = 2.0

#: The fields the Item tab edits, in order: (field, label, kind). `kind` picks the editor and the property type a `$` binds to.
GEOMETRY = [('geometry.x', 'x', 'w'), ('geometry.y', 'y', 'h'), ('geometry.width', 'width', 'w'), ('geometry.height', 'height', 'h')]
BINDABLE = {
	'display.range.min': ('any', ('number', 'any')), 'display.range.max': ('any', ('number', 'any')),
	'display.arc.gradient': ('text', ('text', 'color')),
	'key': ('key', ('key', 'text')), 'text': ('text', ('text', 'key')), 'color': ('color', ('color', 'text')),
	'direction': ('text', ('text',)), 'spacing': ('size', ('size',)),
	**{f: ('size', ('size',)) for f, _, _ in GEOMETRY},
	**{f: ('text', ('text',)) for f in ('number-align', 'display.valueLabel.number-align', 'shared.display.valueLabel.number-align', 'props.numberAlign')},
}

#: Where `number-align` is written for each kind of item: a text item takes it itself, a reading takes it on its value label,
#: a container hands it to every reading below it through `shared:`, and a preset use passes it as the `numberAlign` property.
NUMBER_ALIGN_FIELDS = ('number-align', 'display.valueLabel.number-align', 'shared.display.valueLabel.number-align', 'props.numberAlign')
NUMBER_ALIGN_CHOICES = [('as a whole string', None), ('decimal point', 'decimal'), ('end of the digits', 'end'),
                        ('first special character', 'special:1'), ('last special character', 'special:-1'), ('first colon', 'char::')]
NUMBER_ALIGN_TIP = ('Line a column of values up on the number and not on the whole string. "decimal point" puts every point on one line '
                    '(a value with none acts as if it ended in one); "end of the digits" right-aligns the digits. The unit hangs to the right, '
                    'the text is never changed, and the items of one size group share the line. The other choices anchor on a special character '
                    '(not a digit, letter or space; a leading sign does not count). Type char:X (a character), nth:N (the Nth character) or '
                    'special:N for another, or match:REGEX (the start of the first match; match:REGEX@N for the Nth); a negative N counts from the end.')


def numberAlignField(node: dict, kind: str) -> Optional[str]:
	"""The field this item's number alignment is written to, or None when the item has no number to align."""
	if model.PRESET_KEY in node:
		preset = lib.load(str(node[model.PRESET_KEY]))
		return 'props.numberAlign' if preset is not None and 'numberAlign' in preset.props else None
	if kind in ('text', 'label'):
		return 'number-align'
	if kind == 'realtime.text':
		return 'display.valueLabel.number-align'
	if kind in CONTAINERS:
		return 'shared.display.valueLabel.number-align'
	return None


#: Fields the Item tab has a control for. Everything else an item holds goes to the "more properties" popover.
OWNED = {'type', model.PRESET_KEY, 'name', 'key', 'text', 'color', 'direction', 'spacing', 'flex', 'grid', 'when', 'figures', model.ITEMS_KEY}
#: Where `decimal-scale` and `decimal-align` (the fractional digits at a smaller size) are written, by the same rule as `number-align`.
DECIMAL_PREFIXES = ('', 'display.valueLabel.', 'shared.display.valueLabel.')
DECIMAL_FIELDS = tuple(f'{prefix}{name}' for prefix in DECIMAL_PREFIXES for name in ('decimal-scale', 'decimal-align'))
DECIMAL_ALIGN_CHOICES = [('baseline', None), ('top', 'top'), ('centre', 'center')]
DECIMAL_TIP = ('Draw the digits after the decimal point smaller, as a share of the text size (0.6 = 60%). The integer digits keep their size, '
               'so they still line up with number align. "top" lifts the small digits level with the top of the others, as a superscript.')


def decimalPrefix(node: dict, kind: str) -> Optional[str]:
	"""The prefix the decimal fields of this item are written under, or None for an item with no number (or a preset use)."""
	if model.PRESET_KEY in node:
		return None
	if kind in ('text', 'label'):
		return ''
	if kind == 'realtime.text':
		return 'display.valueLabel.'
	if kind in CONTAINERS:
		return 'shared.display.valueLabel.'
	return None


OWNED_PATHS = ['geometry.x', 'geometry.y', 'geometry.width', 'geometry.height', 'display.range.min', 'display.range.max', 'display.arc.gradient',
               *NUMBER_ALIGN_FIELDS, *DECIMAL_FIELDS]


#: What a new property of each type starts as.
PROP_DEFAULTS = {'number': 50, 'size': '50%', 'text': 'text', 'color': '#2f81f7', 'key': 'environment.temperature.temperature', 'bool': True, 'any': []}
#: What a property made from an unset field starts as.
FIELD_DEFAULTS = {'display.arc.gradient': '$temperature', 'display.range.min': 0, 'display.range.max': 100}


def restOf(node: dict) -> dict:
	"""The node without the fields the Item tab owns."""
	rest = {k: copy.deepcopy(v) for k, v in node.items() if k not in OWNED}
	for path in OWNED_PATHS:
		if model.getField(rest, path) is not None:
			model.setField(rest, path, None)
	return rest


def _groupScopes(node: Any) -> Iterator[str]:
	"""The `name@panel` scopes of the size groups a template joins (`matchingGroup`), which only mean something under that panel."""
	if isinstance(node, dict):
		for k, v in node.items():
			if k == 'matchingGroup':
				group = v.get('group') if isinstance(v, dict) else v
				if isinstance(group, str) and '@' in group and not group.startswith('$'):
					yield group
			else:
				yield from _groupScopes(v)
	elif isinstance(node, list):
		for v in node:
			yield from _groupScopes(v)


def inRealConfig(path: Path) -> bool:
	"""Whether `path` is inside the folder the real LevityDash keeps its config in. The Studio never writes there."""
	from appdirs import AppDirs
	dirs = AppDirs(appname='LevityDash', appauthor='LevityDash.app')
	home = Path.home()
	roots = {Path(dirs.user_config_dir), Path(dirs.user_data_dir), home / 'Library' / 'Application Support' / 'LevityDash', home / '.config' / 'LevityDash'}
	target = path.expanduser().resolve()
	return any(target == r.resolve() or r.resolve() in target.parents for r in roots)


def newItem(kind: str, parentType: str, n: int) -> dict:
	"""A fresh item of `kind`, ready to see on the stage."""
	if kind.startswith('preset:'):
		item = {model.PRESET_KEY: kind.split(':', 1)[1]}
		if parentType not in LAYOUT_PARENTS:
			item['geometry'] = {'x': '4%', 'y': '4%', 'width': '44%', 'height': '44%'}
		return item
	item: Dict[str, Any] = {'type': kind}
	if kind in ('realtime.text', 'realtime.gauge', 'realtime.bar', 'graph', 'mini-graph'):
		item['key'] = 'environment.temperature.temperature'
	elif kind in ('text', 'label'):
		item['text'] = 'Label'
	if kind == 'realtime.bar':
		# A bar with no fill draws only its track.
		item['title'] = False
		item['display'] = {'range': {'min': 0, 'max': 100}, 'fill': {'color': '$accent'}}
	elif kind in ('stack', 'value-stack'):
		item['direction'] = 'Vertical'
		item['items'] = []
	elif kind in ('group', 'titled-group', 'switch', 'spotlight', 'band', 'grid', 'slab-wall', 'slab'):
		item['items'] = []
	if parentType not in LAYOUT_PARENTS and kind != 'spacer':
		off = 8 * (n % 5)
		item['geometry'] = {'x': f'{4 + off}%', 'y': f'{4 + off}%', 'width': '44%', 'height': '44%'}
	return item


# Section: small editors the shared set lacks

class TextEdit(Editor):
	def __init__(self, placeholder: str = ''):
		super().__init__()
		box = QHBoxLayout(self)
		box.setContentsMargins(0, 0, 0, 0)
		self.line = QLineEdit()
		self.line.setPlaceholderText(placeholder)
		self.line.editingFinished.connect(self._emit)
		box.addWidget(self.line, 1)

	def setValue(self, value):
		with QSignalBlocker(self.line):
			self.line.setText('' if value is None else str(value))

	def value(self):
		return self.line.text() or None

	def isEditing(self) -> bool:
		return self.line.hasFocus()


class BoolEdit(Editor):
	def __init__(self):
		super().__init__()
		box = QHBoxLayout(self)
		box.setContentsMargins(0, 0, 0, 0)
		self.check = QCheckBox()
		self.check.toggled.connect(self._emit)
		box.addWidget(self.check)
		box.addStretch(1)

	def setValue(self, value):
		with QSignalBlocker(self.check):
			self.check.setChecked(bool(value))

	def value(self):
		return self.check.isChecked()


class IconEdit(Editor):
	"""A goo clock's weather icon (`text-effect.icon`): on or off, its size, its gap to the first digit and how thick the join is."""

	def __init__(self):
		super().__init__()
		self.kept: dict = {}  # `key` and `kind`, which have no control here
		box = QVBoxLayout(self)
		box.setContentsMargins(0, 0, 0, 0)
		self.check = QCheckBox('joined to the first digit')
		self.check.toggled.connect(self._emit)
		box.addWidget(self.check)
		self.numbers: Dict[str, editors.NumberEdit] = {}
		for name, (standard, lo, hi) in pieces.ICON_SLIDERS.items():
			row = QHBoxLayout()
			label = QLabel(name)
			label.setMinimumWidth(36)
			edit = editors.NumberEdit(lo=lo, hi=hi, step=0.01, decimals=3)
			edit.setValue(standard)
			edit.changed.connect(self._emit)
			row.addWidget(label)
			row.addWidget(edit, 1)
			box.addLayout(row)
			self.numbers[name] = edit

	def setValue(self, value):
		with QSignalBlocker(self.check):
			self.check.setChecked(bool(value))
		given = value if isinstance(value, dict) else {'kind' if value in pieces.ICON_KINDS else 'key': value} if isinstance(value, str) else {}
		self.kept = {k: v for k, v in given.items() if k not in self.numbers}
		for name, edit in self.numbers.items():
			with QSignalBlocker(edit):
				edit.setValue(given.get(name, pieces.ICON_SLIDERS[name][0]))
			edit.setEnabled(bool(value))

	def value(self):
		if not self.check.isChecked():
			return None
		sizes = {n: round(e.value(), 3) for n, e in self.numbers.items() if abs(e.value() - pieces.ICON_SLIDERS[n][0]) > 1e-6}
		return {**self.kept, **sizes} or True

	def isEditing(self) -> bool:
		return any(e.isEditing() for e in self.numbers.values())


_MEASURED = re.compile(r'^\s*(-?\d+(?:\.\d+)?)\s*(.*?)\s*$')


class MeasuredEdit(Editor):
	"""A number on a data key's scale, with the unit selector the key allows.

	With no unit chosen it writes a bare number, which the gauge reads in the unit it shows. With one chosen it writes
	`32\u00b0F`, which it converts, so the file says what it means.
	"""

	def __init__(self, key: Optional[str] = None):
		super().__init__()
		box = QHBoxLayout(self)
		box.setContentsMargins(0, 0, 0, 0)
		self.number = numberEdit(0)
		self.number.changed.connect(self._emit)
		self.unit = QComboBox()
		self.unit.setToolTip('The unit this number is in. "as shown" is a bare number, read in the unit the display shows.')
		self.unit.activated.connect(self._emit)
		box.addWidget(self.number, 1)
		box.addWidget(self.unit)
		self.setKey(key)

	def setKey(self, key: Optional[str]):
		current = self.unit.currentData()
		names = list(presetForKey(key if isinstance(key, str) and '$' not in key else None).units)
		with QSignalBlocker(self.unit):
			self.unit.clear()
			self.unit.addItem('as shown', '')
			for name in names:
				self.unit.addItem(name, name)
			i = self.unit.findData(current or '')
			self.unit.setCurrentIndex(max(i, 0))
		self.unit.setVisible(bool(names))

	def setValue(self, value):
		text = '' if value is None else str(value)
		m = _MEASURED.match(text)
		if not m:
			return
		self.number.setValue(float(m.group(1)))
		unit = m.group(2)
		with QSignalBlocker(self.unit):
			i = self.unit.findData(unit)
			if i < 0 and unit:
				self.unit.addItem(unit, unit)
				i = self.unit.findData(unit)
			self.unit.setCurrentIndex(max(i, 0))
			self.unit.setVisible(self.unit.count() > 1)

	def value(self):
		n = self.number.value()
		unit = self.unit.currentData()
		return f'{n:g}{unit}' if unit else n

	def isEditing(self) -> bool:
		return self.number.isEditing()


class AnyEdit(Editor):
	"""A value that is a list or a mapping (zones, a gradient), as one line of flow YAML, checked as you type."""

	def __init__(self):
		super().__init__()
		box = QHBoxLayout(self)
		box.setContentsMargins(0, 0, 0, 0)
		self.line = QLineEdit()
		self.line.setPlaceholderText('[{from: 0, to: 20, color: $bad}]')
		self.line.editingFinished.connect(self._done)
		box.addWidget(self.line, 1)
		self._value: Any = None

	def _done(self):
		try:
			value = yaml.safe_load(self.line.text())
		except yaml.YAMLError:
			self.line.setStyleSheet('color: #e5484d;')
			return
		self.line.setStyleSheet('')
		self._value = value
		self.changed.emit(value)

	def setValue(self, value):
		self._value = value
		with QSignalBlocker(self.line):
			self.line.setText('' if value is None else yaml.safe_dump(value, default_flow_style=True, width=10000).strip().removesuffix('...').strip())
			self.line.setStyleSheet('')

	def value(self):
		return self._value

	def isEditing(self) -> bool:
		return self.line.hasFocus()


class YamlForm(Editor):
	"""The fields an item has that the Item tab has no control for, as YAML, checked as you type."""

	def __init__(self):
		super().__init__()
		box = QVBoxLayout(self)
		box.setContentsMargins(0, 0, 0, 0)
		self.edit = QPlainTextEdit()
		self.edit.setMinimumHeight(180)
		self.edit.setPlaceholderText('display:\n  range: {min: 0, max: 100}')
		self.error = QLabel()
		self.error.setWordWrap(True)
		self.error.setStyleSheet('color: #e5484d; font-size: 11px;')
		self.error.setVisible(False)
		self.timer = QTimer(self)
		self.timer.setSingleShot(True)
		self.timer.setInterval(500)
		self.timer.timeout.connect(self._parse)
		self.edit.textChanged.connect(self.timer.start)
		box.addWidget(self.edit)
		box.addWidget(self.error)
		self._data: dict = {}
		self.setMinimumWidth(380)

	def setValue(self, value):
		self._data = value or {}
		with QSignalBlocker(self.edit):
			self.edit.setPlainText(yaml.safe_dump(self._data, sort_keys=False, allow_unicode=True) if self._data else '')
		self.error.setVisible(False)

	def value(self):
		return self._data or None

	def _parse(self):
		try:
			data = yaml.safe_load(self.edit.toPlainText()) or {}
			if not isinstance(data, dict):
				raise ValueError('the top level must be a mapping')
		except (yaml.YAMLError, ValueError) as e:
			self.error.setText(str(e).splitlines()[0] if str(e) else 'not valid YAML')
			self.error.setVisible(True)
			return
		self.error.setVisible(False)
		self._data = data
		self.changed.emit(self.value())

	def isEditing(self) -> bool:
		return self.edit.hasFocus()


class MoreEdit(editors._Popover):
	"""`More properties…` as a popover: everything an item holds that has no control of its own."""

	title = 'More properties'

	def __init__(self):
		super().__init__(YamlForm())

	def summary(self) -> str:
		n = len(self._value or {})
		return f'More properties: {n} set' if n else 'More properties: none'


class VarsEdit(Editor):
	"""A dashboard's `vars:` as name and value rows. A row left alone keeps the value the file had, whatever its type."""

	wide = True

	def __init__(self):
		super().__init__()
		self._box = QVBoxLayout(self)
		self._box.setContentsMargins(0, 0, 0, 0)
		self._rows: List[Tuple[QLineEdit, QLineEdit, Any, Any]] = []
		self._holder = QVBoxLayout()
		self._box.addLayout(self._holder)
		add = QPushButton('Add variable')
		add.clicked.connect(lambda: self._add('', None, True))
		self._box.addWidget(add)
		self._data: Dict[str, Any] = {}

	@staticmethod
	def show_(value: Any) -> str:
		return '' if value is None else value if isinstance(value, str) else yaml.safe_dump(value, default_flow_style=True, width=10000).strip().removesuffix('...').strip()

	@staticmethod
	def read(text: str) -> Any:
		if not text.strip() or text.lstrip().startswith('#'):
			return text
		try:
			value = yaml.safe_load(text)
		except yaml.YAMLError:
			return text
		return text if value is None or isinstance(value, str) else value

	def _add(self, name: str, value: Any, new: bool = False):
		row = QWidget()
		line = QHBoxLayout(row)
		line.setContentsMargins(0, 0, 0, 0)
		key, val = QLineEdit(name), QLineEdit(self.show_(value))
		key.setPlaceholderText('name')
		val.setPlaceholderText('value')
		gone = QToolButton()
		gone.setText('\u00d7')
		line.addWidget(key, 2)
		line.addWidget(val, 3)
		line.addWidget(gone)
		entry = (key, val, name, value)
		self._rows.append(entry)
		self._holder.addWidget(row)
		key.editingFinished.connect(self._done)
		val.editingFinished.connect(self._done)
		gone.clicked.connect(lambda: self._remove(entry, row))

	def _remove(self, entry, row):
		self._rows.remove(entry)
		row.setParent(None)
		row.deleteLater()
		self._done()

	def _done(self):
		out: Dict[str, Any] = {}
		for key, val, name, value in self._rows:
			text = key.text().strip()
			if not text:
				continue
			out[text] = value if name and val.text() == self.show_(value) else self.read(val.text())
		if out != self._data:
			self._data = out
			self.changed.emit(copy.deepcopy(out))

	def setValue(self, value):
		self._data = dict(value or {})
		while self._holder.count():
			w = self._holder.takeAt(0).widget()
			if w is not None:
				w.setParent(None)
				w.deleteLater()
		self._rows.clear()
		for k, v in self._data.items():
			self._add(str(k), v)

	def value(self):
		return copy.deepcopy(self._data)

	def isEditing(self) -> bool:
		return any(k.hasFocus() or v.hasFocus() for k, v, _, _ in self._rows)


def numberEdit(value: Any = 0, lo: Optional[float] = None, hi: Optional[float] = None, **kw) -> 'editors.NumberEdit':
	"""A number with a slider. The slider spans the limits when there are some, else a stretch around `value`; the box takes any number inside the limits."""
	v = float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else 0.0
	low = lo if lo is not None else min(0.0, v * 2)
	high = hi if hi is not None else max(100.0, v * 2)
	edit = editors.NumberEdit(lo=-1e5, hi=1e5, step=max(round((high - low) / 100, 2), 0.01), decimals=3, **kw)
	edit.spin.setRange(lo if lo is not None else -1e5, hi if hi is not None else 1e5)
	edit.lo, edit.hi = low, high
	edit._fitSlider()
	return edit


def editorFor(kind: str, spec: Optional[model.PropSpec] = None, ref: str = 'w', measured: Optional[str] = None) -> Editor:
	"""The editor for a value of `kind`. A number and a size carry a slider; a size also carries its unit."""
	if measured is not None and kind in ('number', 'any'):
		return MeasuredEdit(measured)
	if kind == 'number':
		default = spec.default if spec else 0
		return numberEdit(default, spec.lo if spec else None, spec.hi if spec else None)
	if kind == 'size':
		return editors.SizeEdit(nullable=True, autoText='unset', ref=ref if ref in ('w', 'h') else 'full')
	if kind == 'color':
		return editors.ColorEdit()
	if kind == 'key':
		return editors.KeyEdit()
	if kind == 'bool':
		return BoolEdit()
	if kind == 'any':
		return AnyEdit()
	return TextEdit()


def _label(text: str, tip: str = '') -> QLabel:
	label = QLabel(text)
	label.setToolTip(tip)
	label.setMinimumWidth(70)
	return label


# Section: the preview

def scenarioKeys(name: str) -> List[str]:
	"""The keys a Fixture scenario supplies, so the key menus offer them (rooms included: `...#bedroom`)."""
	path = Path(name)
	if not path.suffix:
		path = REPO / 'docs' / 'design-references' / 'scenarios' / f'{name}.yaml'
	try:
		return [str(k) for k in (yaml.safe_load(path.read_text()) or {}).get('keys', {})]
	except (OSError, yaml.YAMLError, AttributeError):
		return []


class PreviewEngine:
	"""One dashboard, booted once offscreen on the Fixture scenario, that every preview loads into.

	Boot costs seconds; a load costs about one. The dashboard is `devtools/design-seed` copied to a temp
	directory, so nothing here reads or writes a real config.
	"""

	def __init__(self, size: Tuple[int, int]):
		from LevityDash.devtools import _boot
		self._boot = _boot
		self.size = size
		# Boot on an empty dashboard: the seed's own dashboard draws graphs that are still working when the first preview replaces them.
		blank = Path(tempfile.mkdtemp(prefix='levity-builder-')) / 'blank.levity'
		blank.write_text('- type: group\n  name: blank\n')
		home = os.environ.get('LEVITYDASH_FIXTURE', '') == 'live-week'
		when = pieces.parseTime('2:47 pm') if home else _boot.FROZEN_TIME
		self.time = '2:47 pm' if home else ''
		self.app, self.dashboard = _boot.boot(levity=str(blank), size=size, settle=2.0, freeze=when)
		panel = self.dashboard.CENTRAL_PANEL
		self.directory = Path(panel.filePath.path).parent
		self.panel = panel
		self.error = ''
		self._drawn: Optional[tuple] = None  # (items, root) as last loaded, to tell a move from any other edit
		self.groups: list = []
		self.scenario = os.environ.get('LEVITYDASH_FIXTURE', '')
		editors.knownKeys()
		editors._keyCache[:] = sorted(set(editors._keyCache) | set(scenarioKeys(self.scenario)))

	def resize(self, size: Tuple[int, int]):
		if size != self.size:
			self.size = size
			self._boot.resizeScene(self.app, size)

	def render(self, items: List[dict], names: Dict[str, tuple], root: Optional[Dict[str, Any]] = None) -> Tuple[QImage, Dict[tuple, QRectF]]:
		"""Draw `items` (a dashboard's item list, each carrying a `name` from `names`) and return the image and each item's rectangle.

		`root` is a dashboard's other keys (`theme`, `vars`, `background`); the file is then a mapping with `items:` beside them.
		An edit that only moves or resizes items, or turns one of the `pieces.LIVE` settings, is made in place; anything else loads the dashboard again, which takes seconds.
		"""
		moved = None if self._drawn is None or self._drawn[1] != root else pieces.liveOnly(self._drawn[0], items)
		self._drawn = None  # until it is on the stage: a failure must not be taken for the last drawing
		if moved is None or not self._place(moved):
			self._reload(items, root)
		self._drawn = (copy.deepcopy(items), copy.deepcopy(root))
		return self._grab(names)

	def _place(self, moved: Dict[str, dict]) -> bool:
		"""Give live items the changed `geometry` and look, by their temporary names. False when one is not there."""
		if not moved:
			return True
		from LevityDash.lib.ui.Geometry import Geometry
		live = self._boot.named_items(self.dashboard.scene)
		if any(name not in live for name in moved):
			return False
		for name, changed in moved.items():
			item = live[name]
			for key, value in changed.items():
				if key == 'geometry':
					item._geometry = Geometry(surface=item, **value)  # the property itself decodes only what a file can hold
					item.geometry.updateSurface()
				else:
					setattr(item, pieces.LIVE[key], value)
		self._settle()
		return True

	def _settle(self):
		self._boot.pump(self.app, 0.05)
		self.app.main_window.view._refitAllText()
		self._boot.pump(self.app, 0.05)

	def _holdBands(self):
		"""Keep every sliding band on its first cards: a card that moves on by itself cannot be edited."""
		from LevityDash.lib.ui.frontends.PySide.Modules.Containers.Band import Band
		for item in self.dashboard.scene.items():
			if isinstance(item, Band):
				item._wanted = lambda: False
				item._stopClock()

	def _reload(self, items: List[dict], root: Optional[Dict[str, Any]]):
		# A changed path makes the dashboard clear the old items first; the same path reconciles them in place, and an item
		# whose key changed then fails to disconnect from its old value. So the two names take turns.
		self._turn = not getattr(self, '_turn', False)
		target = self.directory / ('_preview-a.levity' if self._turn else '_preview-b.levity')
		document: Any = items
		if root:
			document = {k: (items if k == model.ITEMS_KEY else v) for k, v in root.items()}
			document.setdefault(model.ITEMS_KEY, items)
		target.write_text(yaml.safe_dump(document, sort_keys=False, allow_unicode=True), encoding='utf-8')
		self.panel._load(target)
		self._holdBands()
		self._boot.pump(self.app, 0.5)
		self.app.processEvents()
		self._boot.pump(self.app, 0.4)
		self._boot.settleLooks(self.app)

	def _grab(self, names: Dict[str, tuple]) -> Tuple[QImage, Dict[tuple, QRectF]]:
		scene = self.dashboard.scene
		rect = scene.sceneRect()
		image = self._boot.render_image(scene, rect, scale=RENDER_SCALE)
		image.setDevicePixelRatio(RENDER_SCALE)
		self.items = {}
		found = {}
		for name, item in self._boot.named_items(scene).items():
			if name in names:
				box = item.mapRectToScene(item.rect()) if callable(getattr(item, 'rect', None)) else item.sceneBoundingRect()
				found[names[name]] = box.translated(-rect.topLeft())
				self.items[names[name]] = item
		self.groups = groups.collect(scene, names)
		return image, found

	def setTime(self, text: str) -> bool:
		"""Move the preview's clock: every clock on the stage shows the new time at once, without a change animation."""
		when = pieces.parseTime(text)
		if when is None:
			return False
		self.time = text
		self._boot.set_frozen(when)
		plugin = self.dashboard.plugins.get('Fixture', None)
		if plugin is not None:
			plugin.publish()
		for item in self.dashboard.scene.items():
			if hasattr(item, 'offsetSeconds') and callable(getattr(item, 'setTime', None)):
				item.setTime()
		self._settle()
		return True

	def boxes(self, paths) -> Dict[tuple, QRectF]:
		"""Where the items at `paths` are now, in board pixels."""
		origin = self.dashboard.scene.sceneRect().topLeft()
		return {p: self.items[p].mapRectToScene(self.items[p].rect()).translated(-origin) for p in paths if p in self.items}

	def inkRect(self, path: tuple) -> Optional[QRectF]:
		item = self.items.get(path)
		if item is None:
			return None
		scene = self.dashboard.scene
		found = layers.ink(*layers.alone(scene, item, RENDER_SCALE))
		return None if found is None else found.translated(-scene.sceneRect().topLeft())

	def dragLayers(self, path: tuple) -> Optional[Tuple[QImage, QImage, QRectF]]:
		"""The scene without the item, the item alone, and where the second picture goes."""
		item = self.items.get(path)
		if item is None:
			return None
		scene = self.dashboard.scene
		image, source = layers.alone(scene, item, RENDER_SCALE)
		return layers.without(scene, item, RENDER_SCALE), image, source.translated(-scene.sceneRect().topLeft())

	def stop(self):
		self._boot.shutdown(self.dashboard)


def previewDocument(piece: model.Piece, given: Dict[str, Any], fields: Optional[dict] = None) -> Tuple[List[dict], Dict[str, tuple]]:
	"""The dashboard item list for the stage, and the temporary names that find each item again."""
	root = lib.merge(piece.expanded(given), fields) if fields else piece.expanded(given)
	names: Dict[str, tuple] = {}

	def tag(node: dict, path: tuple):
		name = '_n' + '_'.join(map(str, path)) if path else '_n'
		if path and node.get('name'):
			known.setdefault(str(node['name']), []).append(path)
		node['name'] = name
		names[name] = path
		for i, kid in enumerate(node.get(model.ITEMS_KEY) or []):
			if isinstance(kid, dict) and not model.opaque(kid):
				tag(kid, path + (i,))

	known: Dict[str, List[tuple]] = {}
	tag(root, ())
	pieces.followNames(root, known, names)
	root.setdefault('geometry', {'x': '0%', 'y': '0%', 'width': '100%', 'height': '100%'})
	stage = {'type': 'group', 'name': '_stage', 'geometry': {'x': '0%', 'y': '0%', 'width': '100%', 'height': '100%'}, 'items': [root]}
	return [stage], names


#: Items that are slow to draw: the preview can leave them out while something else is being moved.
SLOW_TYPES = ('graph', 'mini-graph', 'polar', 'map')
SLOW_PRESETS = ('graph-', 'sparkline', 'day-column', 'hour-column', 'polar-')


def withoutSlow(node: Any) -> Any:
	"""The preview document without graphs, maps and polar plots. Items keep their temporary names, so their paths hold."""
	if isinstance(node, list):
		return [withoutSlow(k) for k in node if not (isinstance(k, dict) and (str(k.get('type')) in SLOW_TYPES or 'figures' in k
			or str(k.get('preset', '')).startswith(SLOW_PRESETS)))]
	if isinstance(node, dict) and model.ITEMS_KEY in node:
		return {**node, model.ITEMS_KEY: withoutSlow(node[model.ITEMS_KEY])}
	return node


def snapEdges(values: List[float], targets: List[float], reach: float) -> Tuple[float, Optional[float]]:
	"""How far to shift so one of `values` lands on the nearest of `targets` within `reach`: (shift, the target it lands on).
	(0.0, None) when nothing is close enough."""
	best: Tuple[float, Optional[float]] = (0.0, None)
	for v in values:
		for t in targets:
			d = t - v
			if abs(d) <= reach and (best[1] is None or abs(d) < abs(best[0])):
				best = (d, t)
	return best


def snapDrag(rect: QRectF, mode: str, corner: Optional[str], parent: QRectF, others: List[QRectF], reach: float, ink: Optional[QRectF] = None) -> Tuple[QRectF, List[float], List[float]]:
	"""Snap a dragged rect to the parent's and the siblings' edges and centres.

	A move snaps its left, centre and right (and top, middle, bottom); a resize snaps only the edges it drags. Returns the rect and the
	x and y positions of the guides to draw (the lines the rect now sits on).
	"""
	xs = [parent.left(), parent.center().x(), parent.right()]
	ys = [parent.top(), parent.center().y(), parent.bottom()]
	for o in others:
		xs += [o.left(), o.center().x(), o.right()]
		ys += [o.top(), o.center().y(), o.bottom()]
	out = QRectF(rect)
	if mode == 'move':
		mine = [rect] if ink is None else [rect, ink]
		dx, gx = snapEdges([v for r in mine for v in (r.left(), r.center().x(), r.right())], xs, reach)
		dy, gy = snapEdges([v for r in mine for v in (r.top(), r.center().y(), r.bottom())], ys, reach)
		out.translate(dx, dy)
	else:
		corner = corner or ''
		gx = gy = None
		if 'l' in corner:
			d, gx = snapEdges([rect.left()], xs, reach)
			out.setLeft(rect.left() + d)
		if 'r' in corner:
			d, gx = snapEdges([rect.right()], xs, reach)
			out.setRight(rect.right() + d)
		if 't' in corner:
			d, gy = snapEdges([rect.top()], ys, reach)
			out.setTop(rect.top() + d)
		if 'b' in corner:
			d, gy = snapEdges([rect.bottom()], ys, reach)
			out.setBottom(rect.bottom() + d)
		out = out.normalized()
	return out, [] if gx is None else [gx], [] if gy is None else [gy]


# Section: the stage
#: What a tree row's coloured square says: a container, a display, a preset's use, or something kept as written.
KIND_COLOURS = {'container': '#2f81f7', 'display': '#3fb950', 'preset': '#a371f7', 'shorthand': '#8b949e'}
_icons: Dict[str, QIcon] = {}


def _kind(node: Any) -> str:
	if not isinstance(node, dict) or model.opaque(node):
		return 'shorthand'
	if model.PRESET_KEY in node:
		return 'preset'
	return 'container' if model.holds(node) or not node.get('type') else 'display'


def _kindIcon(kind: str) -> QIcon:
	if kind not in _icons:
		pix = QPixmap(14, 14)
		pix.fill(Qt.GlobalColor.transparent)
		p = QPainter(pix)
		p.setRenderHint(QPainter.RenderHint.Antialiasing)
		p.setPen(Qt.PenStyle.NoPen)
		p.setBrush(QColor(KIND_COLOURS[kind]))
		p.drawRoundedRect(QRectF(2, 2, 10, 10), 3, 3)
		p.end()
		_icons[kind] = QIcon(pix)
	return _icons[kind]


class ItemTree(QTreeWidget):
	"""The item tree. A row dragged onto another row says where it wants to go; the builder moves it in the model and
	draws the tree again, so Qt never moves a row itself."""

	moved = Signal(tuple, tuple, int)  # path, new parent's path, index in it
	left = Signal()  # the pointer left the tree
	keyDropped = Signal(tuple, str)  # item path, key dragged from the Keys tab

	def __init__(self):
		super().__init__()
		self.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
		self.setDefaultDropAction(Qt.DropAction.MoveAction)

	def dragEnterEvent(self, event):
		if event.mimeData().hasFormat(KEY_MIME):
			return event.acceptProposedAction()
		super().dragEnterEvent(event)

	def dragMoveEvent(self, event):
		if event.mimeData().hasFormat(KEY_MIME):
			return event.acceptProposedAction()
		super().dragMoveEvent(event)

	def leaveEvent(self, event):
		self.left.emit()
		super().leaveEvent(event)

	def dropEvent(self, event):
		if event.mimeData().hasFormat(KEY_MIME):
			row = self.itemAt(event.position().toPoint())
			if row is not None:
				self.keyDropped.emit(row.data(0, Qt.ItemDataRole.UserRole), bytes(event.mimeData().data(KEY_MIME)).decode())
			return event.acceptProposedAction()
		source, target = self.currentItem(), self.itemAt(event.position().toPoint())
		event.ignore()
		if source is None or target is None:
			return
		path, over = source.data(0, Qt.ItemDataRole.UserRole), target.data(0, Qt.ItemDataRole.UserRole)
		where = self.dropIndicatorPosition()
		Pos = QAbstractItemView.DropIndicatorPosition
		if where == Pos.OnItem:
			self.moved.emit(path, over, -1)  # into it, at the end
		elif over:
			self.moved.emit(path, over[:-1], over[-1] + (1 if where == Pos.BelowItem else 0))


class Stage(QWidget):
	"""The picture, with the selected item outlined. Click selects; a drag moves or resizes it."""

	selected = Signal(tuple)
	dragged = Signal(tuple, dict)  # path, geometry in % of the parent
	dragDone = Signal()
	parentAsked = Signal()  # Esc: select the selected item's parent
	siblingAsked = Signal(int)  # [ and ]: select the previous or next item in the same container
	keyDropped = Signal(tuple, str)  # item path, key dragged from the Keys tab
	dragStarted = Signal()  # the first movement of a drag or a nudge, before anything is moved

	HANDLE = 9
	SNAP = 6  # view pixels

	def __init__(self):
		super().__init__()
		self.image: Optional[QImage] = None
		self.rects: Dict[tuple, QRectF] = {}
		self.path: Optional[tuple] = None
		self.movable = False
		self._drag: Optional[tuple] = None
		self.stacked = False  # the selected item is placed by a stack: dragging it frees the stack first
		self.keepRatio = False  # corners keep the item's shape; Shift frees it
		self.ink: Dict[tuple, QRectF] = {}  # where each item's drawn pixels are
		self.layers: Optional[tuple] = None  # (scene without the item, the item alone, its place, the item's box) while dragging
		self.snap = True  # drags stick to the parent's and the siblings' edges and centres; Alt held turns it off
		self.guides: Tuple[List[float], List[float]] = ([], [])
		self.marks: List[QRectF] = []  # boxes the Size groups tab points at, in scene pixels
		self.zoom = 1.0  # Ctrl + wheel zooms about the pointer, a middle-button drag pans, 0 shows the whole picture again
		self.pan = QPointF()
		self._panning: Optional[tuple] = None
		self.areaTags: Dict[tuple, str] = {}  # item path -> the grid area it fills, drawn as a badge while its grid or one of its cells is selected
		self.hover: Optional[tuple] = None  # the item under the pointer, here or in the tree: a thin outline, never a selection
		self.setMinimumSize(320, 220)
		self.setMouseTracking(True)
		self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
		self.setAcceptDrops(True)

	def dragEnterEvent(self, event):
		if event.mimeData().hasFormat(KEY_MIME):
			event.acceptProposedAction()

	def dragMoveEvent(self, event):
		if event.mimeData().hasFormat(KEY_MIME):
			self.setHover(self.hit(self._toScene(event.position())))
			event.acceptProposedAction()

	def dropEvent(self, event):
		hit = self.hit(self._toScene(event.position()))
		self.setHover(None)
		if hit is not None and event.mimeData().hasFormat(KEY_MIME):
			self.keyDropped.emit(hit, bytes(event.mimeData().data(KEY_MIME)).decode())
			event.acceptProposedAction()

	def keyPressEvent(self, event):
		"""Arrow keys move the selected item by 1% of its parent; Shift 5%, Alt 0.1%."""
		if event.key() == Qt.Key.Key_0:
			return self.resetView()
		if event.key() == Qt.Key.Key_Escape:
			return self.parentAsked.emit()
		if event.key() in (Qt.Key.Key_BracketLeft, Qt.Key.Key_BracketRight):
			return self.siblingAsked.emit(-1 if event.key() == Qt.Key.Key_BracketLeft else 1)
		if event.key() == Qt.Key.Key_Z and not event.modifiers() & Qt.KeyboardModifier.ControlModifier:
			return self.zoomToSelection()
		step = {Qt.Key.Key_Left: (-1, 0), Qt.Key.Key_Right: (1, 0), Qt.Key.Key_Up: (0, -1), Qt.Key.Key_Down: (0, 1)}.get(event.key())
		rect = self.rects.get(self.path) if self.path else None
		if step is None or rect is None or not (self.movable or self.stacked):
			return super().keyPressEvent(event)
		if self.stacked:
			self.dragStarted.emit()
			rect = self.rects.get(self.path)
			if self.stacked or rect is None:
				return
		mods = event.modifiers()
		size = 5 if mods & Qt.KeyboardModifier.ShiftModifier else 0.1 if mods & Qt.KeyboardModifier.AltModifier else 1
		parent = self.rects.get(self.path[:-1])
		if parent is None:
			parent = QRectF(QPointF(), self.sceneSize()) if self.image else QRectF(0, 0, 1, 1)
		if parent.width() <= 0 or parent.height() <= 0:
			return
		if mods & Qt.KeyboardModifier.ControlModifier:  # exactly one board pixel
			size = 100 / (parent.width() if step[0] else parent.height())
		x = (rect.x() - parent.x()) / parent.width() * 100 + step[0] * size
		y = (rect.y() - parent.y()) / parent.height() * 100 + step[1] * size
		self.rects[self.path] = rect.translated(step[0] * size * parent.width() / 100, step[1] * size * parent.height() / 100)
		self.update()
		self.dragged.emit(self.path, {'x': pieces.pct(x), 'y': pieces.pct(y)})
		self.dragDone.emit()

	def show_(self, image: QImage, rects: Dict[tuple, QRectF]):
		self.image, self.rects = image, rects
		self.layers, self.ink = None, {}
		self.update()

	def select(self, path: Optional[tuple], movable: bool):
		self.path, self.movable = path, movable
		self.update()

	def setHover(self, path: Optional[tuple]):
		if path != self.hover:
			self.hover = path
			self.update()

	def leaveEvent(self, event):
		self.setHover(None)
		super().leaveEvent(event)

	def setMarks(self, rects: List[QRectF]):
		self.marks = list(rects)
		self.update()

	def sceneSize(self):
		"""The picture's size in board pixels (it is rendered larger, to stay sharp when zoomed)."""
		return self.image.deviceIndependentSize()

	def zoomToSelection(self):
		rect = self.rects.get(self.path) if self.path is not None else None
		if self.image is None or rect is None or rect.isEmpty():
			return
		size = self.sceneSize()
		fit = min(self.width() / size.width(), self.height() / size.height())
		want = min(self.width() / rect.width(), self.height() / rect.height()) * 0.85
		self.zoom, self.pan = max(1.0, min(8.0, want / fit)), QPointF()
		if self.zoom > 1.0:
			self.pan = QPointF(self.width() / 2, self.height() / 2) - self._toView(rect).center()
		self.update()

	def _fit(self) -> Tuple[float, QPointF]:
		if self.image is None:
			return 1.0, QPointF()
		size = self.sceneSize()
		fit = min(self.width() / size.width(), self.height() / size.height())
		scale = fit * self.zoom
		return scale, QPointF((self.width() - size.width() * scale) / 2, (self.height() - size.height() * scale) / 2) + self.pan

	def resetView(self):
		self.zoom, self.pan = 1.0, QPointF()
		self.update()

	def zoomAt(self, pos: QPointF, factor: float):
		"""Change the zoom by `factor` (1 is the whole picture, up to 8) keeping the point under `pos` where it is."""
		zoom = max(1.0, min(8.0, self.zoom * factor))
		if zoom == self.zoom:
			return
		spot = self._toScene(pos)
		self.zoom, self.pan = zoom, QPointF()
		scale, off = self._fit()
		self.pan = pos - (off + spot * scale)
		if zoom == 1.0:
			self.pan = QPointF()
		self.update()

	def wheelEvent(self, event):
		if event.modifiers() & Qt.KeyboardModifier.ControlModifier and self.image is not None:
			self.zoomAt(event.position(), 1.0015 ** event.angleDelta().y())
			event.accept()
		else:
			super().wheelEvent(event)

	def _toScene(self, pos: QPointF) -> QPointF:
		scale, off = self._fit()
		return QPointF((pos.x() - off.x()) / scale, (pos.y() - off.y()) / scale)

	def _toView(self, rect: QRectF) -> QRectF:
		scale, off = self._fit()
		return QRectF(off.x() + rect.x() * scale, off.y() + rect.y() * scale, rect.width() * scale, rect.height() * scale)

	def paintEvent(self, _):
		p = QPainter(self)
		p.fillRect(self.rect(), self.palette().window())
		if self.image is None:
			return
		scale, off = self._fit()
		p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
		whole = QRectF(off, self.sceneSize() * scale)
		if self.layers is None:
			p.drawImage(whole, self.image)
		else:
			under, over, place, box = self.layers
			p.drawImage(whole, under)
			now = self.rects.get(self.path, box)
			sx, sy = now.width() / box.width(), now.height() / box.height()
			p.drawImage(self._toView(QRectF(now.x() + (place.x() - box.x()) * sx, now.y() + (place.y() - box.y()) * sy, place.width() * sx, place.height() * sy)), over)
		if self.marks:
			p.setPen(QPen(QColor('#ffb020'), 2))
			p.setBrush(QColor(255, 176, 32, 50))
			for m in self.marks:
				p.drawRect(self._toView(m))
		if self.hover is not None and self.hover != self.path and self.hover in self.rects:
			p.setPen(QPen(QColor('#2f81f7'), 1, Qt.PenStyle.DashLine))
			p.setBrush(QColor(47, 129, 247, 38))
			p.drawRect(self._toView(self.rects[self.hover]))
		if self.areaTags:
			p.setFont(QFont(p.font().family(), 9, QFont.Weight.DemiBold))
			for path, name in self.areaTags.items():
				if path not in self.rects:
					continue
				cell = self._toView(self.rects[path])
				p.setPen(QPen(QColor('#a371f7'), 1, Qt.PenStyle.DashLine))
				p.setBrush(Qt.BrushStyle.NoBrush)
				p.drawRect(cell)
				tag = QRectF(cell.x(), cell.y(), min(cell.width(), p.fontMetrics().horizontalAdvance(name) + 10), 16)
				p.fillRect(tag, QColor('#a371f7'))
				p.setPen(QColor('#ffffff'))
				p.drawText(tag, Qt.AlignmentFlag.AlignCenter, name)
		if self.path is not None and self.path in self.rects:
			r = self._toView(self.rects[self.path])
			p.setPen(QPen(QColor('#2f81f7'), 2))
			p.setBrush(Qt.BrushStyle.NoBrush)
			p.drawRect(r)
			inked = self.inkNow()
			if inked is not None:
				p.setPen(QPen(QColor('#2ee6c8'), 1))
				p.drawRect(self._toView(inked))
			p.setPen(QPen(QColor('#ff3d9a'), 1, Qt.PenStyle.DashLine))
			for x in self.guides[0]:
				v = self._toView(QRectF(x, 0, 0, 0)).x()
				p.drawLine(QPointF(v, 0), QPointF(v, self.height()))
			for y in self.guides[1]:
				v = self._toView(QRectF(0, y, 0, 0)).y()
				p.drawLine(QPointF(0, v), QPointF(self.width(), v))
			p.setPen(QPen(QColor('#2f81f7'), 2))
			if self.movable or self.stacked:
				p.setBrush(QColor('#2f81f7'))
				for c in (r.topLeft(), r.topRight(), r.bottomLeft(), r.bottomRight()):
					p.drawRect(QRectF(c.x() - self.HANDLE / 2, c.y() - self.HANDLE / 2, self.HANDLE, self.HANDLE))
			self._paintBadge(p, r)

	def inkNow(self) -> Optional[QRectF]:
		"""The selected item's ink box, carried along with its box during a drag."""
		found = self.ink.get(self.path)
		if found is None or self.layers is None:
			return found
		box, now = self.layers[3], self.rects.get(self.path, self.layers[3])
		sx, sy = now.width() / box.width(), now.height() / box.height()
		return QRectF(now.x() + (found.x() - box.x()) * sx, now.y() + (found.y() - box.y()) * sy, found.width() * sx, found.height() * sy)

	def sizeText(self, path: tuple) -> str:
		"""The selected item's size in dashboard pixels and as a share of its parent, for the badge under it."""
		rect = self.rects[path]
		parent = self.rects.get(path[:-1]) if path else None
		if parent is None:
			parent = QRectF(QPointF(), self.sceneSize()) if self.image else rect
		share = (rect.width() / parent.width() * 100 if parent.width() else 0, rect.height() / parent.height() * 100 if parent.height() else 0)
		return f'{rect.width():.0f} × {rect.height():.0f} px  ·  {share[0]:.1f}% × {share[1]:.1f}%'

	def _paintBadge(self, p: QPainter, r: QRectF):
		text = self.sizeText(self.path)
		box = QRectF(0, 0, p.fontMetrics().horizontalAdvance(text) + 12, p.fontMetrics().height() + 6)
		below = r.bottom() + 6 + box.height() <= self.height()
		box.moveTo(max(2, min(r.left(), self.width() - box.width() - 2)), r.bottom() + 6 if below else max(2, r.top() - 6 - box.height()))
		p.setPen(Qt.PenStyle.NoPen)
		p.setBrush(QColor(20, 24, 31, 220))
		p.drawRoundedRect(box, 4, 4)
		p.setPen(QColor('#e6edf3'))
		p.drawText(box, Qt.AlignmentFlag.AlignCenter, text)

	def _corner(self, pos: QPointF) -> Optional[str]:
		if self.path is None or self.path not in self.rects or not (self.movable or self.stacked):
			return None
		r = self._toView(self.rects[self.path])
		for name, c in (('tl', r.topLeft()), ('tr', r.topRight()), ('bl', r.bottomLeft()), ('br', r.bottomRight())):
			if abs(pos.x() - c.x()) <= self.HANDLE and abs(pos.y() - c.y()) <= self.HANDLE:
				return name
		return None

	def hit(self, point: QPointF) -> Optional[tuple]:
		"""The smallest item under the point."""
		best = None
		for path, rect in self.rects.items():
			if path and rect.contains(point) and (best is None or rect.width() * rect.height() <= self.rects[best].width() * self.rects[best].height()):
				best = path
		return best if best is not None else (() if () in self.rects and self.rects[()].contains(point) else None)

	def mousePressEvent(self, event):
		pos = event.position()
		if event.button() == Qt.MouseButton.MiddleButton:
			self._panning = (pos, QPointF(self.pan))
			self.setCursor(Qt.CursorShape.ClosedHandCursor)
			return
		corner = self._corner(pos)
		if corner:
			self._drag = ('resize', corner, pos, QRectF(self.rects[self.path]))
			self._moved = False
			return
		if self.path in self.rects and (self.movable or self.stacked) and self._toView(self.rects[self.path]).contains(pos):
			self._drag = ('move', None, pos, QRectF(self.rects[self.path]))
			self._moved = False
			return
		hit = self.hit(self._toScene(pos))
		if hit is not None:
			self.selected.emit(hit)
			# A piece a stack places can be picked up and moved in one gesture.
			if self.stacked and self.path == hit and hit in self.rects:
				self._drag = ('move', None, pos, QRectF(self.rects[hit]))
				self._moved = False

	def mouseMoveEvent(self, event):
		pos = event.position()
		if self._panning is not None:
			start, pan = self._panning
			self.pan = pan + (pos - start)
			self.update()
			return
		if self._drag is None:
			corner = self._corner(pos)
			self.setHover(None if corner else self.hit(self._toScene(pos)))
			self.setCursor(Qt.CursorShape.SizeFDiagCursor if corner in ('tl', 'br') else Qt.CursorShape.SizeBDiagCursor if corner else Qt.CursorShape.ArrowCursor)
			return
		mode, corner, start, rect = self._drag
		if not self._moved:
			if (pos - start).manhattanLength() < 3:
				return
			self._moved = True
			self.dragStarted.emit()
			if self.stacked:  # it could not be freed
				self._drag = None
				return
		scale, _ = self._fit()
		dx, dy = (pos.x() - start.x()) / scale, (pos.y() - start.y()) / scale
		new = QRectF(rect)
		if mode == 'move':
			new.translate(dx, dy)
		else:
			if 'l' in corner:
				new.setLeft(rect.left() + dx)
			if 'r' in corner:
				new.setRight(rect.right() + dx)
			if 't' in corner:
				new.setTop(rect.top() + dy)
			if 'b' in corner:
				new.setBottom(rect.bottom() + dy)
			new = new.normalized()
			if self.keepRatio and not event.modifiers() & Qt.KeyboardModifier.ShiftModifier and rect.width() > 0 and rect.height() > 0:
				sx, sy = new.width() / rect.width(), new.height() / rect.height()
				k = sx if abs(sx - 1) >= abs(sy - 1) else sy
				w, h = rect.width() * k, rect.height() * k
				new = QRectF(rect.right() - w if 'l' in corner else rect.left(), rect.bottom() - h if 't' in corner else rect.top(), w, h)
		parent = self.rects.get(self.path[:-1]) if self.path else None
		if parent is None:
			parent = QRectF(QPointF(), self.sceneSize()) if self.image else QRectF(0, 0, 1, 1)
		if parent.width() <= 0 or parent.height() <= 0:
			return
		if self.snap and not event.modifiers() & Qt.KeyboardModifier.AltModifier:
			others = [r for p, r in self.rects.items() if p and p != self.path and p[:-1] == self.path[:-1]]
			others += [r for p, r in self.ink.items() if p and p[:len(self.path)] != self.path and self.path[:len(p)] != p]
			inked = self.ink.get(self.path)
			if inked is not None and mode == 'move':
				inked = inked.translated(new.topLeft() - rect.topLeft())
			before = QRectF(new)
			new, gx, gy = snapDrag(new, mode, corner, parent, others, self.SNAP / scale, inked if mode == 'move' else None)
			if mode == 'resize' and self.keepRatio and not event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
				new, gx, gy = before, [], []
			self.guides = (gx, gy)
		else:
			self.guides = ([], [])
		geometry = {
			'x': pieces.pct((new.x() - parent.x()) / parent.width() * 100), 'y': pieces.pct((new.y() - parent.y()) / parent.height() * 100),
			'width': pieces.pct(new.width() / parent.width() * 100), 'height': pieces.pct(new.height() / parent.height() * 100),
		}
		if mode == 'move':
			geometry = {k: geometry[k] for k in ('x', 'y')}  # a move keeps the size the item already has
		self.rects[self.path] = new
		self.update()
		self.dragged.emit(self.path, geometry)

	def mouseReleaseEvent(self, _):
		if self._panning is not None:
			self._panning = None
			self.setCursor(Qt.CursorShape.ArrowCursor)
		if self._drag is not None:
			self._drag = None
			self.guides = ([], [])
			self.update()
			self.dragDone.emit()


# Section: the Item tab

class FieldRow(QWidget):
	"""One field of the selected item: label, editor, and the `$` that binds it to a preset property."""

	edited = Signal(str, object)
	bindClicked = Signal(str, QWidget)
	unbound = Signal(str)

	def __init__(self, field: str, label: str, editor: Editor, bindable: bool = True, tip: str = ''):
		super().__init__()
		self.field = field
		self.editor = editor
		box = QHBoxLayout(self)
		box.setContentsMargins(0, 0, 0, 0)
		box.setSpacing(4)
		box.addWidget(_label(label, tip or field))
		box.addWidget(editor, 1)
		self.chip = QLabel()
		self.chip.setStyleSheet('font-weight: 700; padding: 2px 6px; border: 1px solid palette(mid); border-radius: 8px;')
		self.chip.setVisible(False)
		box.addWidget(self.chip, 1)
		self.bind = QToolButton()
		self.bind.setText('$')
		self.bind.setToolTip('Bind this field to a preset property')
		self.bind.setVisible(bindable)
		self.bind.clicked.connect(lambda: self.bindClicked.emit(field, self.bind))
		box.addWidget(self.bind)
		editor.changed.connect(lambda v: self.edited.emit(field, v))

	def show_(self, value: Any, bound: Optional[str]):
		"""`bound` is the `$name` text when the field holds a reference."""
		self.editor.setVisible(bound is None)
		self.chip.setVisible(bound is not None)
		if bound is not None:
			self.chip.setText(bound)
		else:
			self.editor.setValue(value)


class ItemTab(QWidget):
	"""The selected item's fields."""

	def __init__(self, builder: 'Builder'):
		super().__init__()
		self.builder = builder
		self.rows: Dict[str, FieldRow] = {}
		self.outer = QVBoxLayout(self)
		self.outer.setContentsMargins(8, 8, 8, 8)
		self.holder = QWidget()
		self.layout_ = QVBoxLayout(self.holder)
		self.layout_.setContentsMargins(0, 0, 0, 0)
		scroll = QScrollArea()
		scroll.setWidgetResizable(True)
		scroll.setFrameShape(QFrame.Shape.NoFrame)
		scroll.setWidget(self.holder)
		self.outer.addWidget(scroll)

	def clear(self):
		self.rows.clear()
		while self.layout_.count():
			w = self.layout_.takeAt(0).widget()
			if w is not None:
				w.setParent(None)
				w.deleteLater()

	def load(self, path: Optional[tuple]):
		self.clear()
		piece = self.builder.piece
		node = piece.node(path) if path is not None else None
		if node is None and path and isinstance(piece.raw(path), str):
			head = Section('Item (a data key)', expanded=True)
			self.layout_.addWidget(head)
			self._row(head, '=', 'key', editors.KeyEdit(), bindable=False, value=piece.raw(path))
			self.layout_.addStretch(1)
			return
		if node is None:
			self.layout_.addWidget(QLabel('Select an item in the tree or on the preview.'))
			self.layout_.addStretch(1)
			return
		if piece.root is not None and not path:
			head = Section('Dashboard', expanded=True)
			self.layout_.addWidget(head)
			if piece.root:
				extras = {k: v for k, v in piece.root.items() if k != model.ITEMS_KEY}
				themes = [(n, n) for n in theme.available()]
				if 'theme' not in extras or isinstance(extras['theme'], str):
					self._row(head, '#theme', 'theme', editors.ChoiceEdit(themes, editable=True), bindable=False, value=extras.get('theme'))
				else:
					inline = extras['theme']
					self._row(head, '#theme.extends', 'theme extends', editors.ChoiceEdit(themes, editable=True), bindable=False, value=inline.get('extends'))
					self._row(head, '#theme.colors', 'theme colours', VarsEdit(), bindable=False, value=inline.get('colors') if isinstance(inline.get('colors'), dict) else {})
					self._row(head, '#theme.fonts', 'theme fonts', VarsEdit(), bindable=False, value=inline.get('fonts') if isinstance(inline.get('fonts'), dict) else {})
				self._row(head, '#vars', 'vars', VarsEdit(), bindable=False, value=extras.get('vars') if isinstance(extras.get('vars'), dict) else {})
				rest = {k: v for k, v in extras.items() if k not in ('vars', 'theme')}
				self._row(head, '#root', 'other root keys', MoreEdit(), bindable=False, value=rest)
				note = 'Pick a theme and set the $names items read. Other root keys (background, an inline theme) are YAML; the items are the tree on the left.'
			else:
				note = 'A bare list of items has no root keys. The items are the tree on the left.'
			hint = QLabel(note)
			hint.setWordWrap(True)
			hint.setStyleSheet('color: palette(placeholder-text);')
			self.layout_.addWidget(hint)
			self.layout_.addStretch(1)
			return
		if model.opaque(node):
			head = Section('Item (shorthand)', expanded=True)
			self.layout_.addWidget(head)
			self._row(head, '=', 'as written', AnyEdit(), bindable=False, value=node)
			hint = QLabel('A stack reads this one-key form with its own rules, so the Studio keeps it as written. Edit it here as YAML; it can be moved, duplicated and deleted.')
			hint.setWordWrap(True)
			hint.setStyleSheet('color: palette(placeholder-text);')
			self.layout_.addWidget(hint)
			self.layout_.addStretch(1)
			return
		kind = str(node.get('type') or '')
		parent = piece.node(path[:-1]) if path else None
		inLayout = parent is not None and str(parent.get('type')) in LAYOUT_PARENTS

		head = Section('Item', expanded=True)
		self.layout_.addWidget(head)
		if model.PRESET_KEY in node:
			self._row(head, model.PRESET_KEY, 'preset', editors.ChoiceEdit([(n, n) for n in lib.available()], editable=True), bindable=False, value=node[model.PRESET_KEY])
		else:
			type_ = editors.ChoiceEdit([(k, k) for k in CONTAINERS + DISPLAYS], editable=True)
			self._row(head, 'type', 'type', type_, bindable=False, value=kind)
		self._row(head, 'name', 'name', TextEdit('optional'), bindable=False, value=node.get('name'))
		if kind in ('realtime.text', 'realtime.gauge', 'realtime.bar', 'graph', 'mini-graph'):
			self._row(head, 'key', 'key', editors.KeyEdit(), value=node.get('key'))
		if kind in ('text', 'label'):
			self._row(head, 'text', 'text', TextEdit(), value=node.get('text'))
		if kind in ('graph', 'mini-graph'):
			plots = Section('Plots', expanded=True)
			self.layout_.addWidget(plots)
			self._row(plots, 'figures', '', graphs.GraphPlotsEdit(), bindable=False, value=node.get('figures'))
		if kind in ('realtime.gauge', 'realtime.bar'):
			scale = Section('Scale', expanded=True)
			self.layout_.addWidget(scale)
			for field, label in (('display.range.min', 'min'), ('display.range.max', 'max')):
				self._row(scale, field, label, MeasuredEdit(self._keyOf(node)), value=model.getField(node, field))
			if kind == 'realtime.gauge':
				self._row(scale, 'display.arc.gradient', 'gradient', editors.ChoiceEdit([('$temperature', '$temperature'), ('$load', '$load')], editable=True),
				          value=model.getField(node, 'display.arc.gradient'))
		if kind in ('text', 'label'):
			color = editors.ColorEdit(nullable=True)
			self._row(head, 'color', 'color', color, value=node.get('color'))
		aligned = numberAlignField(node, kind)
		if aligned is not None:
			value = model.getField(node, aligned)
			choices = NUMBER_ALIGN_CHOICES
			if aligned.startswith('props.'):
				# a preset's own default is on when the instance says nothing, so "off" must be written, as `none`
				choices = [(label, 'none' if v is None else v) for label, v in choices]
				if value is None:
					value = lib.load(str(node[model.PRESET_KEY])).props['numberAlign'].default
			row = self._row(head, aligned, 'number align', editors.AnchorEdit(choices), bindable=not aligned.startswith('props.'), value=value)
			row.setToolTip(NUMBER_ALIGN_TIP)
		prefix = decimalPrefix(node, kind)
		if prefix is not None:
			row = self._row(head, f'{prefix}decimal-scale', 'decimal size', editors.NumberEdit(autoText='full size', lo=0.1, hi=1.0, step=0.05, decimals=2),
			                bindable=False, value=model.getField(node, f'{prefix}decimal-scale'))
			row.setToolTip(DECIMAL_TIP)
			self._row(head, f'{prefix}decimal-align', 'decimal align', editors.ChoiceEdit(DECIMAL_ALIGN_CHOICES), bindable=False,
			          value=model.getField(node, f'{prefix}decimal-align'))
		if kind in ('stack', 'value-stack'):
			self._row(head, 'direction', 'direction', editors.ChoiceEdit([('Vertical', 'Vertical'), ('Horizontal', 'Horizontal')]), value=node.get('direction'))
			self._row(head, 'spacing', 'spacing', editors.SizeEdit(nullable=True, ref='full'), value=node.get('spacing'))
		if kind == layout.GRID_KIND:
			self._row(head, 'spacing', 'spacing', editors.SizeEdit(nullable=True, ref='full'), value=node.get('spacing'))
		parentKind = str(parent.get('type')) if parent is not None else ''
		flexContainer, flexItem = kind in layout.STACK_KINDS, parentKind in layout.STACK_KINDS
		gridContainer, gridItem = kind == layout.GRID_KIND, parentKind == layout.GRID_KIND
		if flexContainer or flexItem or gridContainer or gridItem:
			arrange = Section('Layout (CSS flex and grid)', expanded=True)
			self.layout_.addWidget(arrange)
			if flexContainer or flexItem:
				edit = layout.FlexEdit()
				edit.setRoles(flexContainer, flexItem)
				self._row(arrange, 'flex', 'flex', edit, bindable=False, value=node.get('flex'))
			if gridContainer or gridItem:
				edit = layout.GridEdit()
				edit.setRoles(gridContainer, gridItem)
				if gridItem:
					edit.setAreaNames(layout.areaNames((parent.get('grid') or {}).get('areas')))
				self._row(arrange, 'grid', 'grid', edit, bindable=False, value=node.get('grid'))

		if kind == 'moon':
			moon = Section('Moon', expanded=True)
			self.layout_.addWidget(moon)
			self._row(moon, 'look', 'look', editors.ChoiceEdit([('flat', None), ('realistic', 'realistic')]), bindable=False, value=node.get('look'))
			if node.get('look') == 'realistic':
				for name, (standard, lo, hi) in pieces.MOON_SLIDERS.items():
					self._row(moon, name, name, editors.NumberEdit(lo=lo, hi=hi, step=0.05, decimals=2), bindable=False, value=node.get(name, standard))
		effect = node.get('text-effect')
		if 'format' in node and isinstance(effect, dict) and effect.get('style') == 'goo':
			icon = Section('Weather icon', expanded=True)
			self.layout_.addWidget(icon)
			self._row(icon, 'text-effect.icon', '', IconEdit(), bindable=False, value=effect.get('icon'))

		where = Section('Geometry' + (' (a share of its parent; in a stack it sets the size)' if inLayout else ' (a share of its parent)'), expanded=True)
		self.layout_.addWidget(where)
		for field, label, ref in GEOMETRY:
			self._row(where, field, label, editors.SizeEdit(nullable=True, ref=ref), value=model.getField(node, field))

		more = Section('When and more', expanded=True)
		self.layout_.addWidget(more)
		self._row(more, 'when', 'when', editors.WhenEdit(), bindable=False, value=node.get('when'))
		rest = restOf(node)
		self._row(more, '*', 'more', MoreEdit(), bindable=False, value=rest)
		self.layout_.addStretch(1)

	def _keyOf(self, node: dict) -> Optional[str]:
		key = node.get('key')
		ref = model.wholeRef(key)
		if ref is None:
			return key if isinstance(key, str) else None
		given = self.builder.given.get(ref)
		spec = self.builder.piece.props.get(ref)
		return str(given if given is not None else spec.default if spec else '')

	def _row(self, section: Section, field: str, label: str, editor: Editor, bindable: bool = True, value: Any = None):
		row = FieldRow(field, label, editor, bindable)
		bound = value if isinstance(value, str) and model.wholeRef(value) else None
		row.show_(value, bound)
		row.edited.connect(self.builder.editField)
		row.bindClicked.connect(self.builder.bindMenu)
		row.chip.mousePressEvent = lambda e, f=field: self.builder.unbind(f)
		row.chip.setToolTip('Click to unbind: the field takes the property\'s default as a plain value')
		section.addRow(row)
		self.rows[field] = row
		return row


# Section: the Properties tab

class PropRow(QFrame):
	"""One property the preset declares."""

	changed = Signal(str)  # the property's name
	removed = Signal(str)
	renamed = Signal(str, str)
	typed = Signal(str)

	def __init__(self, spec: model.PropSpec, measured: Optional[str] = None):
		super().__init__()
		self.spec = spec
		self.setFrameShape(QFrame.Shape.StyledPanel)
		box = QVBoxLayout(self)
		box.setContentsMargins(8, 6, 8, 6)
		top = QHBoxLayout()
		self.name = QLineEdit(spec.name)
		self.name.setStyleSheet('font-weight: 700;')
		self.name.editingFinished.connect(self._renamed)
		self.type = QComboBox()
		self.type.addItems(model.TYPES)
		self.type.setCurrentText(spec.type)
		self.type.activated.connect(self._typed)
		gone = QToolButton()
		gone.setText('Remove')
		gone.clicked.connect(lambda: self.removed.emit(self.spec.name))
		top.addWidget(self.name, 1)
		top.addWidget(self.type)
		top.addWidget(gone)
		box.addLayout(top)
		self.default = editorFor(spec.kind(), spec, 'full', measured)
		self.default.setValue(spec.default)
		self.default.changed.connect(self._default)
		line = QHBoxLayout()
		line.addWidget(_label('default'))
		line.addWidget(self.default, 1)
		box.addLayout(line)
		if spec.type == 'number':
			for attr, text in (('lo', 'min'), ('hi', 'max')):
				edit = numberEdit(getattr(spec, attr), autoText='none')
				edit.setValue(getattr(spec, attr))
				edit.changed.connect(lambda v, a=attr: self._limit(a, v))
				row = QHBoxLayout()
				row.addWidget(_label(text))
				row.addWidget(edit, 1)
				box.addLayout(row)
		self.doc = QLineEdit(spec.doc)
		self.doc.setPlaceholderText('what it does (shown as a tooltip)')
		self.doc.editingFinished.connect(self._doc)
		row = QHBoxLayout()
		row.addWidget(_label('note'))
		row.addWidget(self.doc, 1)
		box.addLayout(row)

	def _renamed(self):
		new = re.sub(r'[^\w-]+', '-', self.name.text()).strip('-')
		if new and new != self.spec.name:
			self.renamed.emit(self.spec.name, new)

	def _typed(self, _):
		self.spec.type = self.type.currentText()
		self.typed.emit(self.spec.name)

	def _default(self, value):
		self.spec.default = value
		self.changed.emit(self.spec.name)

	def _limit(self, attr: str, value):
		setattr(self.spec, attr, value)
		self.changed.emit(self.spec.name)

	def _doc(self):
		self.spec.doc = self.doc.text()
		self.changed.emit(self.spec.name)


class PropsTab(QWidget):
	def __init__(self, builder: 'Builder'):
		super().__init__()
		self.builder = builder
		outer = QVBoxLayout(self)
		outer.setContentsMargins(8, 8, 8, 8)
		bar = QHBoxLayout()
		add = QToolButton()
		add.setText('Add property')
		add.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
		menu = QMenu(add)
		for kind in model.TYPES:
			menu.addAction(kind, lambda k=kind: builder.addProp(k))
		add.setMenu(menu)
		bar.addWidget(add)
		bar.addWidget(QLabel('A field uses one with the $ button in the Item tab.'))
		bar.addStretch(1)
		outer.addLayout(bar)
		doc = QHBoxLayout()
		doc.addWidget(_label('note'))
		self.doc = QLineEdit()
		self.doc.setPlaceholderText('what the preset is, in a line')
		self.doc.editingFinished.connect(self._doc)
		doc.addWidget(self.doc, 1)
		outer.addLayout(doc)
		self.holder = QWidget()
		self.list = QVBoxLayout(self.holder)
		self.list.setContentsMargins(0, 0, 0, 0)
		scroll = QScrollArea()
		scroll.setWidgetResizable(True)
		scroll.setFrameShape(QFrame.Shape.NoFrame)
		scroll.setWidget(self.holder)
		outer.addWidget(scroll)

	def _doc(self):
		if self.doc.text() != self.builder.piece.doc:
			self.builder.push()
			self.builder.piece.doc = self.doc.text()
			self.builder.refreshYaml()

	def load(self):
		with QSignalBlocker(self.doc):
			self.doc.setText(self.builder.piece.doc)
		while self.list.count():
			w = self.list.takeAt(0).widget()
			if w is not None:
				w.setParent(None)
				w.deleteLater()
		for spec in self.builder.piece.props.values():
			row = PropRow(spec, self.builder.piece.measuredKey(spec.name, self.builder.given))
			row.changed.connect(self.builder.propChanged)
			row.removed.connect(self.builder.removeProp)
			row.renamed.connect(self.builder.renameProp)
			row.typed.connect(self.builder.retypeProp)
			self.list.addWidget(row)
		if not self.builder.piece.props:
			self.list.addWidget(QLabel('No properties yet. Bind a field with its $ button, or add one here.'))
		self.list.addStretch(1)


# Section: the Instance tab

class InstanceTab(QWidget):
	"""A value for every property, and what a dashboard would store for it."""

	def __init__(self, builder: 'Builder'):
		super().__init__()
		self.builder = builder
		self.editors: Dict[str, Editor] = {}
		outer = QVBoxLayout(self)
		outer.setContentsMargins(8, 8, 8, 8)
		self.holder = QWidget()
		self.list = QVBoxLayout(self.holder)
		self.list.setContentsMargins(0, 0, 0, 0)
		scroll = QScrollArea()
		scroll.setWidgetResizable(True)
		scroll.setFrameShape(QFrame.Shape.NoFrame)
		scroll.setWidget(self.holder)
		outer.addWidget(scroll, 1)
		outer.addWidget(QLabel('A dashboard stores:'))
		self.out = QPlainTextEdit()
		self.out.setReadOnly(True)
		self.out.setMaximumHeight(150)
		outer.addWidget(self.out)

	def load(self):
		while self.list.count():
			w = self.list.takeAt(0).widget()
			if w is not None:
				w.setParent(None)
				w.deleteLater()
		self.editors.clear()
		piece = self.builder.piece
		for name, spec in piece.props.items():
			row = QWidget()
			box = QHBoxLayout(row)
			box.setContentsMargins(0, 0, 0, 0)
			label = _label(name, spec.doc or name)
			editor = editorFor(spec.kind(), spec, 'full', piece.measuredKey(name, self.builder.given))
			editor.setToolTip(spec.doc)
			editor.setValue(self.builder.given.get(name, spec.default))
			editor.changed.connect(lambda v, n=name: self.builder.setGiven(n, v))
			reset = QToolButton()
			reset.setText('↺')
			reset.setToolTip('Back to the preset\'s default')
			reset.clicked.connect(lambda _=False, n=name: self.builder.resetGiven(n))
			box.addWidget(label)
			box.addWidget(editor, 1)
			box.addWidget(reset)
			self.list.addWidget(row)
			self.editors[name] = editor
		if not piece.props:
			self.list.addWidget(QLabel('The preset has no properties, so an instance is just its name.'))
		use = Section('This use: fields beyond the properties', expanded=True)
		self.list.addWidget(use)
		self.useEditors: Dict[str, Editor] = {}
		for field, label, ref in GEOMETRY:
			editor = editors.SizeEdit(nullable=True, ref=ref)
			editor.setValue(model.getField(self.builder.fields, field))
			editor.changed.connect(lambda v, f=field: self.builder.setUseField(f, v))
			row = QWidget()
			box = QHBoxLayout(row)
			box.setContentsMargins(0, 0, 0, 0)
			box.addWidget(_label(label, f'{field} on the instance, merged over the preset'))
			box.addWidget(editor, 1)
			use.addRow(row)
			self.useEditors[field] = editor
		self.list.addStretch(1)
		self.refresh()

	def sync(self):
		piece = self.builder.piece
		for name, editor in self.editors.items():
			if isinstance(editor, MeasuredEdit):
				editor.setKey(piece.measuredKey(name, self.builder.given))
			if name in piece.props and not editor.isEditing():
				editor.setValue(self.builder.given.get(name, piece.props[name].default))
		self.refresh()

	def refresh(self):
		piece = self.builder.piece
		text = yaml.safe_dump([piece.instance(self.builder.given, self.builder.fields)], sort_keys=False, allow_unicode=True)
		bad = piece.problems(self.builder.given)
		self.out.setPlainText(text + ''.join(f'# {b}\n' for b in bad))


# Section: the window

class Builder(QWidget):
	"""The builder window. `piece` is the preset being built; `given` is the instance the stage draws."""

	def __init__(self, path: Optional[Path] = None, engine: Optional[PreviewEngine] = None, size: Tuple[int, int] = (640, 400), dashboard: bool = False):
		super().__init__()
		self.setWindowTitle('Studio builder')
		self.engine = engine or PreviewEngine(size)
		self.piece = model.Piece()
		self.given: Dict[str, Any] = {}
		self.fields: Dict[str, Any] = {}  # the fields the instance sets beyond its properties (geometry, name)
		self.path: Optional[Path] = None
		#: A dashboard open for editing: the file's text as read (the patcher keeps what did not change) and its data as last saved.
		self.source: Optional[str] = None
		self.saved: Any = None
		self.selection: Optional[tuple] = ()
		self.history: List[Tuple[model.Piece, Dict[str, Any]]] = []
		self.future: List[Tuple[model.Piece, Dict[str, Any]]] = []
		self.light = False
		self._bindSource: Optional[str] = None
		self.fileButtons: Dict[str, QPushButton] = {}
		self.timer = QTimer(self)
		self.timer.setSingleShot(True)
		self.timer.setInterval(SETTLE_MS)
		self.timer.timeout.connect(self.redraw)
		self._build()
		self.resize(1500, 860)
		if path is not None and dashboard:
			self.openDashboard(path)
		elif path is not None:
			self.openFile(path)
		else:
			self.loadPiece(model.Piece(), {})
		QShortcut(QKeySequence.StandardKey.Undo, self, self.undo)
		QShortcut(QKeySequence.StandardKey.Redo, self, self.redo)
		QShortcut(QKeySequence.StandardKey.Save, self, self.save)
		# A focused field would keep Undo for its own text; the builder's history covers every control, so it takes the keys.
		self._keys = UndoKeys(self)
		QApplication.instance().installEventFilter(self._keys)

	# layout

	def _build(self):
		outer = QVBoxLayout(self)
		outer.setContentsMargins(0, 0, 0, 0)
		bar = QHBoxLayout()
		bar.setContentsMargins(8, 6, 8, 0)
		self.name = QLineEdit()
		self.name.setMaximumWidth(220)
		self.name.setPlaceholderText('preset name')
		self.name.editingFinished.connect(self._named)
		self.nameLabel = QLabel('Preset')
		bar.addWidget(self.nameLabel)
		bar.addWidget(self.name)
		self.newButton = QPushButton('New')
		self.newButton.clicked.connect(self.newPiece)
		bar.addWidget(self.newButton)
		self.openButton = QToolButton()
		self.openButton.setText('Open')
		self.openButton.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
		self.openMenu = QMenu(self.openButton)
		self.openMenu.aboutToShow.connect(self._fillOpenMenu)
		self.openButton.setMenu(self.openMenu)
		bar.addWidget(self.openButton)
		for text, fn, tip in (
			('Save', self.save, 'Write the preset file'),
			('Save as…', self.saveAs, ''), ('Copy preset', self.copyPreset, 'Copy the preset file\'s YAML'), ('Copy instance', self.copyInstance, 'Copy what a dashboard stores for this instance'),
		):
			button = QPushButton(text)
			button.setToolTip(tip)
			button.clicked.connect(lambda _=False, f=fn: f())
			bar.addWidget(button)
			self.fileButtons[text] = button
		self.undoButton = QPushButton('Undo')
		self.undoButton.clicked.connect(self.undo)
		self.redoButton = QPushButton('Redo')
		self.redoButton.clicked.connect(self.redo)
		bar.addWidget(self.undoButton)
		bar.addWidget(self.redoButton)
		bar.addStretch(1)
		self.stageBox = QComboBox()
		self.stageBox.addItems(list(STAGES))
		self.stageBox.setToolTip('The size of the area the preset is drawn in')
		self.stageBox.activated.connect(lambda _: self.schedule())
		bar.addWidget(self.stageBox)
		self.themePicker = ThemePicker()
		self.themePicker.setToolTip('The colour theme: the preview is drawn in it, and for a dashboard it is written to the file as `theme:` on Save')
		self.themePicker.picked.connect(self._themePicked)
		bar.addWidget(self.themePicker)
		self.themeButton = QPushButton('Light')
		self.themeButton.setCheckable(True)
		self.themeButton.toggled.connect(self.setLight)
		self.snapBox = QCheckBox('Snap')
		self.snapBox.setChecked(True)
		self.snapBox.setToolTip('Drags stick to the edges and centres of the parent and the siblings. Hold Alt to drag free.')
		bar.addWidget(self.snapBox)
		bar.addWidget(self.themeButton)
		outer.addLayout(bar)
		outer.addLayout(self._pieceBar())

		split = QSplitter(Qt.Orientation.Horizontal)
		outer.addWidget(split, 1)

		left = QWidget()
		lbox = QVBoxLayout(left)
		lbox.setContentsMargins(8, 8, 4, 8)
		tools = QHBoxLayout()
		self.addButton = QToolButton()
		self.addButton.setText('Add item')
		self.addButton.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
		menu = self.addMenu = QMenu(self.addButton)
		menu.addSection('Containers')
		for kind in CONTAINERS:
			menu.addAction(kind, lambda k=kind: self.addItem(k))
		menu.addSection('Displays')
		for kind in DISPLAYS:
			menu.addAction(kind, lambda k=kind: self.addItem(k))
		menu.addSection('Presets')
		styles = menu.addMenu('Graph styles')
		for name in lib.available():
			target = styles if name.startswith('graph-') else menu
			target.addAction(name, lambda n=name: self.addItem(f'preset:{n}'))
		self.addButton.setMenu(menu)
		tools.addWidget(self.addButton)
		moves = QHBoxLayout()
		for text, fn, tip, row in (('Duplicate', self.duplicateItem, '', tools), ('To preset', self.extractPreset, 'Save the selected item as a preset of its own and use that preset here', tools),
		                           ('Delete', self.deleteItem, 'Remove the selected item and what is inside it', moves),
		                           ('▲', lambda: self.moveItem(-1), 'Earlier', moves), ('▼', lambda: self.moveItem(1), 'Later', moves)):
			b = QToolButton()
			b.setText(text)
			b.setToolTip(tip)
			b.clicked.connect(lambda _=False, f=fn: f())
			row.addWidget(b)
		tools.addStretch(1)
		moves.addStretch(1)
		# Two rows: one row of six buttons set the tree column's minimum width, which left the preview a sliver in a one-window Studio.
		lbox.addLayout(tools)
		lbox.addLayout(moves)
		self.filterBox = QLineEdit()
		self.filterBox.setPlaceholderText('Filter items…')
		self.filterBox.setClearButtonEnabled(True)
		self.filterBox.setToolTip('Show only the items whose type, name or key contains this text, with the containers around them')
		self.filterBox.textChanged.connect(self.applyFilter)
		lbox.addWidget(self.filterBox)
		self.tree = ItemTree()
		self.tree.setHeaderHidden(True)
		self.tree.setMinimumWidth(200)
		self.tree.moved.connect(self.relocateItem)
		self.tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
		self.tree.customContextMenuRequested.connect(self._treeMenu)
		# Only while the tree has the focus, so a text field keeps its own copy and paste.
		for key, fn in ((QKeySequence.StandardKey.Copy, self.copyItem), (QKeySequence.StandardKey.Paste, self.pasteItem),
		                (QKeySequence.StandardKey.Delete, self.deleteItem), (QKeySequence('Ctrl+D'), self.duplicateItem),
		                (QKeySequence('Ctrl+G'), self.wrapItem), (QKeySequence('Ctrl+Shift+G'), self.unwrapItem),
		                (QKeySequence('Alt+Up'), lambda: self.moveItem(-1)), (QKeySequence('Alt+Down'), lambda: self.moveItem(1))):
			QShortcut(key, self.tree, fn).setContext(Qt.ShortcutContext.WidgetShortcut)
		self.tree.currentItemChanged.connect(self._treePicked)
		self.collapsed: set = set()  # paths of the rows the user folded; kept across the redraws an edit causes
		self.tree.itemCollapsed.connect(lambda row: self.collapsed.add(row.data(0, Qt.ItemDataRole.UserRole)))
		self.tree.itemExpanded.connect(lambda row: self.collapsed.discard(row.data(0, Qt.ItemDataRole.UserRole)))
		self.tree.setMouseTracking(True)
		self.tree.itemEntered.connect(lambda row, _c: self.stage.setHover(row.data(0, Qt.ItemDataRole.UserRole)))
		self.tree.left.connect(lambda: self.stage.setHover(None))
		lbox.addWidget(self.tree, 1)
		split.addWidget(left)

		middle = QWidget()
		mbox = QVBoxLayout(middle)
		mbox.setContentsMargins(4, 8, 4, 8)
		self.stage = Stage()
		self.stage.selected.connect(self.select)
		self.stage.dragged.connect(self._dragged)
		self.stage.dragStarted.connect(self._dragStarted)
		self.snapBox.toggled.connect(lambda on: setattr(self.stage, 'snap', on))
		self.stage.dragDone.connect(self._dragDone)
		self.stage.parentAsked.connect(self.selectParent)
		self.stage.siblingAsked.connect(self.selectSibling)
		self.stage.keyDropped.connect(self._keyDropped)
		self.tree.keyDropped.connect(self._keyDropped)
		mbox.addWidget(self.stage, 1)
		self.status = QLabel()
		self.status.setWordWrap(True)
		self.status.setStyleSheet('color: palette(placeholder-text);')
		mbox.addWidget(self.status)
		split.addWidget(middle)

		self.tabs = QTabWidget()
		self.itemTab = ItemTab(self)
		self.propsTab = PropsTab(self)
		self.instanceTab = InstanceTab(self)
		self.yamlView = QPlainTextEdit()
		self.yamlView.setReadOnly(True)
		self.groupsTab = GroupsTab(self)
		self.keysTab = KeysTab(self)
		self.tabs.addTab(self.itemTab, 'Item')
		self.tabs.addTab(self.propsTab, 'Properties')
		self.tabs.addTab(self.instanceTab, 'Instance')
		self.tabs.addTab(self.groupsTab, 'Size groups')
		self.tabs.addTab(self.keysTab, 'Keys')
		self.tabs.addTab(self.yamlView, 'YAML')
		self.tabs.setMinimumWidth(440)
		self.tabs.currentChanged.connect(lambda _: self.refreshYaml())
		split.addWidget(self.tabs)
		split.setStretchFactor(1, 1)
		split.setSizes([260, 700, 540])

	# loading

	def loadPiece(self, piece: model.Piece, given: Dict[str, Any], path: Optional[Path] = None, source: Optional[str] = None):
		self.piece, self.given, self.path = piece, dict(given), path
		self.source = source
		self.saved = piece.dashboard() if piece.root is not None else None
		self.fields = {}
		self.original = piece.copy() if piece.root is not None else None
		self._applyMode()
		self._searchPath()
		self.history.clear()
		self.future.clear()
		with QSignalBlocker(self.name):
			self.name.setText(piece.name)
		self.selection = ()
		self.rebuildAll()
		self.redraw()

	def _themePicked(self, name: str):
		"""A dashboard keeps the pick as its root `theme:` (undoable, written by Save); a preset only draws in it."""
		if self.piece.root is None:
			self.schedule()
			return
		theme.set_override(None)
		inline = isinstance((self.piece.root or {}).get('theme'), dict)
		self.editField('#theme.extends' if inline else '#theme', None if name == theme.DEFAULT_NAME and not inline else name)

	def themeSizes(self) -> dict:
		"""The size tokens (type and spacing scales) of the theme the dashboard in the preview uses."""
		spec = (self.piece.root or {}).get('theme')
		return (theme.override() or theme.decode(spec)).sizes()

	def _syncThemePicker(self):
		"""A dashboard's picker shows the theme its file names, not a forced one."""
		if self.piece.root is None:
			return
		spec = self.piece.root.get('theme')
		name = spec.get('extends') if isinstance(spec, dict) else spec
		self.themePicker.show(name if name in theme.available() else theme.DEFAULT_NAME)

	def rebuildAll(self):
		self.rebuildTree()
		self.propsTab.load()
		self.instanceTab.load()
		self.itemTab.load(self.selection)
		self._updateHistory()
		self.refreshYaml()

	def _searchPath(self):
		"""Let the library find the presets this Studio saves, so a nested use and the Open menu see them."""
		if not Builder._searching:
			Builder._searching = True
			lib.add_search_path(lambda: [state.stateDir() / 'presets'])

	_searching = False

	def newPiece(self):
		self.loadPiece(model.Piece(), {})

	def _fillOpenMenu(self):
		self.openMenu.clear()
		for name in lib.available():
			self.openMenu.addAction(name, lambda n=name: self.openNamed(n))
		self.openMenu.addSeparator()
		self.openMenu.addAction('File\u2026', self.openDialog)
		self.openMenu.addAction('Dashboard\u2026', self.openDashboardDialog)

	def openDialog(self):
		start = str(state.stateDir() / 'presets')
		name, _ = QFileDialog.getOpenFileName(self, 'Open a preset', start, 'Preset (*.yaml *.yml *.levity)')
		if name:
			self.openFile(Path(name))

	def openFile(self, path: Path):
		try:
			text = path.read_text()
			data = yaml.safe_load(text) or {}
		except (OSError, yaml.YAMLError) as e:
			self.status.setText(f'Could not read {path.name}: {e}')
			return
		try:
			if isinstance(data, dict) and model.TEMPLATE_KEY in data:
				piece = model.Piece.fromText(path.stem, text)
			else:
				# A plain item file (a gauge preset from the design references): a preset with no properties.
				items = data if isinstance(data, list) else data.get('items') if isinstance(data, dict) else None
				template = items[0] if isinstance(items, list) and len(items) == 1 else {'type': 'group', 'items': items or []}
				piece = model.Piece(path.stem, {}, template)
		except lib.PresetError as e:
			self.status.setText(f'{path.name} is not a usable preset: {e}')
			return
		self.loadPiece(piece, {}, path if path.parent == state.stateDir() / 'presets' else None)
		self.status.setText(f'Opened {path.name}')

	# dashboards

	def _applyMode(self):
		"""A dashboard has no properties or instance: its tabs, name box and copy buttons give way to the file's."""
		dashboard = self.piece.root is not None
		self.nameLabel.setText('Dashboard' if dashboard else 'Preset')
		self.name.setReadOnly(dashboard)
		self.name.setPlaceholderText('file' if dashboard else 'preset name')
		for text in ('Copy preset', 'Copy instance'):
			self.fileButtons[text].setVisible(not dashboard)
		self.fileButtons['Save'].setToolTip('Write the dashboard file: only what changed' if dashboard else 'Write the preset file')
		for widget in (self.propsTab, self.instanceTab):
			self.tabs.setTabVisible(self.tabs.indexOf(widget), not dashboard)
		if dashboard and self.tabs.currentWidget() in (self.propsTab, self.instanceTab):
			self.tabs.setCurrentWidget(self.itemTab)
		self.tabs.setTabText(self.tabs.indexOf(self.yamlView), 'File' if dashboard else 'YAML')
		self._title()

	def _title(self):
		if self.piece.root is None:
			self.setWindowTitle('Studio builder')
			return
		mark = ' \u2022' if self.isDirty() else ''
		self.setWindowTitle(f'Studio \u00b7 {self.path.name if self.path else self.piece.name}{mark}')

	def isDirty(self) -> bool:
		return self.piece.root is not None and self.piece.dashboard() != self.saved

	def openDashboardDialog(self):
		start = str(self.path.parent if self.path else Path.cwd())
		name, _ = QFileDialog.getOpenFileName(self, 'Open a dashboard', start, 'Dashboard (*.levity *.yaml *.yml)')
		if name:
			self.openDashboard(Path(name))

	def openDashboard(self, path: Path):
		"""Open a dashboard file (a list of items, or a mapping with `items:`) to edit and save back."""
		try:
			text = path.read_text(encoding='utf-8')
			data = yaml.safe_load(text)
			piece = model.Piece.fromDashboard(path.stem, data)
		except (OSError, yaml.YAMLError, ValueError) as e:
			self.status.setText(f'Could not open {path.name}: {e}')
			return
		# The home board's graphs take many seconds to draw each time; its own copy starts without them.
		with QSignalBlocker(self.skipGraphs):
			self.skipGraphs.setChecked(path.parent.name == 'boards' and path.name == 'home.levity')
		self.stageBox.setCurrentText('Dashboard 1440x900')
		theme.set_override(None)
		self.loadPiece(piece, {}, path, text)
		self.status.setText(f'Opened {path.name}' + ('; it is in the real config folder, so Save asks for another place' if inRealConfig(path) else ''))

	def dashboardPatch(self) -> 'yamlpatch.Patched':
		data = self.piece.dashboard()
		return yamlpatch.patch(self.source, data) if self.source else yamlpatch.Patched(yamlpatch.dump(data), False, 'a new file')

	def saveDashboard(self, path: Optional[Path] = None):
		path = path or self.path
		if path is None or inRealConfig(path):
			self.saveAs()
			return
		patched = self.dashboardPatch()
		path.parent.mkdir(parents=True, exist_ok=True)
		path.write_text(patched.text, encoding='utf-8')
		self.path, self.source, self.saved = path, patched.text, self.piece.dashboard()
		self._title()
		self.status.setText(f'Saved {path}' + ('; the rest of the file is as it was' if patched.exact else f'; rewritten in full ({patched.why})'))

	def openNamed(self, name: str):
		"""Open a preset the library finds by name: the user's, then the ones that ship."""
		lib.clear_cache()
		try:
			preset = lib.load(name)
		except lib.PresetError as e:
			self.status.setText(str(e))
			return
		if preset is None:
			self.status.setText(f'No preset called {name}')
			return
		source = Path(preset.source) if preset.source else None
		self.loadPiece(model.Piece.fromPreset(preset), {}, source if source and source.parent == state.stateDir() / 'presets' else None)
		self.status.setText(f'Opened {name}' + ('' if self.path else ' (a shipped preset: Save writes your own copy, which takes its place)'))

	# saving

	def presetText(self) -> str:
		return yaml.safe_dump(self.piece.asData(), sort_keys=False, allow_unicode=True, width=120)

	def defaultPath(self) -> Path:
		return state.stateDir() / 'presets' / f'{self.piece.name}.yaml'

	def save(self):
		if self.piece.root is not None:
			self.saveDashboard()
			return
		path = self.path or self.defaultPath()
		path.parent.mkdir(parents=True, exist_ok=True)
		path.write_text(self.presetText())
		lib.clear_cache()
		self.path = path
		self.status.setText(f'Saved {path}')

	def saveAs(self):
		if self.piece.root is not None:
			start = self.path if self.path and not inRealConfig(self.path) else state.stateDir() / 'dashboards' / f'{self.piece.name}.levity'
			name, _ = QFileDialog.getSaveFileName(self, 'Save the dashboard', str(start), 'Dashboard (*.levity)')
			if name and inRealConfig(Path(name)):
				self.status.setText('The Studio does not write to the real config folder; pick another place')
			elif name:
				self.saveDashboard(Path(name))
			return
		name, _ = QFileDialog.getSaveFileName(self, 'Save the preset', str(self.path or self.defaultPath()), 'Preset (*.yaml)')
		if name:
			self.path = Path(name)
			self.save()

	def copyPreset(self):
		QApplication.clipboard().setText(self.presetText())
		self.status.setText('Copied the preset file')

	def copyInstance(self):
		QApplication.clipboard().setText(yaml.safe_dump([self.piece.instance(self.given, self.fields)], sort_keys=False, allow_unicode=True))
		self.status.setText('Copied the instance')

	def _named(self):
		if self.piece.root is not None:
			return
		name = re.sub(r'[^\w-]+', '-', self.name.text()).strip('-') or 'new-preset'
		if name != self.piece.name:
			self.push()
			self.piece.name = name
			self.path = None
			self.refreshYaml()
		with QSignalBlocker(self.name):
			self.name.setText(name)

	# history

	_lastEdit = None  # (field, selection, when) of the last edit, None after an undo or another kind of change

	def push(self):
		self._lastEdit = None
		self.history.append((self.piece.copy(), dict(self.given)))
		del self.history[:-100]
		self.future.clear()
		self._updateHistory()

	def _dropPush(self):
		"""Forget the undo step `push` just made, for an edit that turned out to change nothing."""
		self.history.pop()
		self._updateHistory()

	def _updateHistory(self):
		self.undoButton.setEnabled(bool(self.history))
		self.redoButton.setEnabled(bool(self.future))
		self._title()

	def undo(self):
		if self.history:
			self.future.append((self.piece.copy(), dict(self.given)))
			self.piece, self.given = self.history.pop()
			self._restored()

	def redo(self):
		if self.future:
			self.history.append((self.piece.copy(), dict(self.given)))
			self.piece, self.given = self.future.pop()
			self._restored()

	def _restored(self):
		self._lastEdit = None
		if self.piece.node(self.selection or ()) is None:
			self.selection = ()
		with QSignalBlocker(self.name):
			self.name.setText(self.piece.name)
		self.rebuildAll()
		self.schedule()

	# the tree

	def rebuildTree(self):
		with QSignalBlocker(self.tree):
			self.tree.clear()

			def add(parent, node, path):
				if not isinstance(node, dict):
					label, detail = 'key', str(node)
				elif model.opaque(node):
					label, detail = 'shorthand', str(next(iter(node)))
				else:
					label = str(node.get('type') or (f"preset: {node[model.PRESET_KEY]}" if model.PRESET_KEY in node else 'group' if model.ITEMS_KEY in node else 'text' if 'format' in node else '?'))
					detail = node.get('name') or node.get('key') or node.get('text') or {'%p': 'am/pm'}.get(node.get('format'), node.get('format'))
					if not path and self.piece.root is not None:
						label, detail = 'dashboard', self.path.name if self.path else self.piece.name
				row = QTreeWidgetItem([f'{label}  ·  {detail}' if detail else label])
				row.setIcon(0, _kindIcon(_kind(node)))
				row.setData(0, Qt.ItemDataRole.UserRole, path)
				(parent.addChild if parent is not None else self.tree.addTopLevelItem)(row)
				if isinstance(node, dict) and not model.opaque(node):
					for i, kid in enumerate(node.get(model.ITEMS_KEY) or []):
						add(row, kid, path + (i,))
				row.setExpanded(path not in self.collapsed)

			add(None, self.piece.template, ())
		self.applyFilter()
		self._selectRow()

	def foldAll(self, expand: bool):
		"""Open or close every row of the tree below the dashboard row."""
		stack = [self.tree.topLevelItem(i) for i in range(self.tree.topLevelItemCount())]
		while stack:
			row = stack.pop()
			if row.parent() is not None or expand:
				row.setExpanded(expand)
			stack += [row.child(i) for i in range(row.childCount())]

	def applyFilter(self, _text: str = ''):
		"""Hide the rows that do not match the filter box, keeping every row that holds a match."""
		needle = self.filterBox.text().strip().casefold()

		def visit(row) -> bool:
			hit = not needle or needle in row.text(0).casefold()
			kids = [visit(row.child(i)) for i in range(row.childCount())]
			show = hit or any(kids)
			row.setHidden(not show)
			if needle and any(kids):
				row.setExpanded(True)
			return show

		root = self.tree.invisibleRootItem()
		for i in range(root.childCount()):
			visit(root.child(i))

	def _selectRow(self):
		it = self.tree.invisibleRootItem()
		stack = [it.child(i) for i in range(it.childCount())]
		while stack:
			row = stack.pop()
			if row.data(0, Qt.ItemDataRole.UserRole) == self.selection:
				with QSignalBlocker(self.tree):
					self.tree.setCurrentItem(row)
				return
			stack += [row.child(i) for i in range(row.childCount())]

	def _treePicked(self, row, _):
		if row is not None:
			self.select(row.data(0, Qt.ItemDataRole.UserRole), fromTree=True)

	def select(self, path: tuple, fromTree: bool = False):
		while path and self.piece.raw(path) is None:
			path = path[:-1]  # the stage can show items a nested preset makes; the tree holds only this preset's own
		self.selection = path
		if not fromTree:
			self._selectRow()
		self.itemTab.load(path)
		self.groupsTab.selectionChanged()
		self.keysTab.selectionChanged()
		self._syncStage()

	def selectSibling(self, step: int):
		"""Select the previous (-1) or next (1) item in the same container; the ends do not wrap."""
		if not self.selection:
			return
		parent = self.piece.node(self.selection[:-1])
		count = len(parent.get(model.ITEMS_KEY) or []) if parent is not None else 0
		at = self.selection[-1] + step
		if 0 <= at < count:
			self.select(self.selection[:-1] + (at,))

	def selectParent(self):
		"""Select the selected item's parent container; a top-level item has none, so nothing changes."""
		if self.selection and len(self.selection) > 1:
			self.select(self.selection[:-1])
	def _keyDropped(self, path: tuple, key: str):
		"""A key from the Keys tab landed on an item: select it and set its key."""
		if not self.keysTab.useText(key, path):
			self.status.setText('That item takes no key: drop it on a realtime or graph item.')

	def _movable(self) -> bool:
		if not self.selection:
			return False
		parent = self.piece.node(self.selection[:-1])
		return parent is not None and str(parent.get('type')) not in LAYOUT_PARENTS

	def _areaTags(self) -> Dict[tuple, str]:
		"""The area name of every item in the selected grid, or in the grid the selected item sits in."""
		if self.selection is None or self.piece is None:
			return {}
		grid = self.selection
		node = self.piece.node(grid)
		if node is None or str(node.get('type')) != layout.GRID_KIND:
			grid = self.selection[:-1]
			node = self.piece.node(grid) if self.selection else None
		if node is None or str(node.get('type')) != layout.GRID_KIND:
			return {}
		tags = {}
		for i, kid in enumerate(node.get(model.ITEMS_KEY) or []):
			spec = kid.get('grid') if isinstance(kid, dict) else None
			if isinstance(spec, dict) and spec.get('area'):
				tags[grid + (i,)] = str(spec['area'])
		return tags

	def _syncStage(self):
		self.stage.areaTags = self._areaTags()
		path = self.selection
		self.stage.stacked = bool(path) and str((self.piece.node(path[:-1]) or {}).get('type')) == 'stack'
		node = self.piece.node(path) if path else None
		self.stage.keepRatio = node is not None and (str(node.get('type')) in ('moon', 'text', 'label', 'clock') or 'format' in node or 'text' in node)
		self.stage.select(path, self._movable())
		self.freeButton.setEnabled(bool(self._freeable()))
		self._ready.start()
		editors.CONTEXT.ref = self._refPixels

	def _refPixels(self, kind: str = 'w') -> float:
		"""The pixels a '%' of the selected item's parent spans, for the size editors' unit switch."""
		parent = self.stage.rects.get(self.selection[:-1]) if self.selection else None
		size = self.engine.size
		if kind == 'h':
			return parent.height() if parent is not None else float(size[1])
		return parent.width() if parent is not None else float(size[0])

	# editing items

	def addItem(self, kind: str):
		self.push()
		target = self.selection if self.selection is not None else ()
		node = self.piece.node(target)
		if node is None or model.opaque(node) or (str(node.get('type')) not in CONTAINERS and model.ITEMS_KEY not in node):
			target = target[:-1]
			node = self.piece.node(target)
		count = len(node.get(model.ITEMS_KEY) or [])
		path = self.piece.add(target, newItem(kind, str(node.get('type')), count))
		self.selection = path
		self.rebuildAll()
		self._syncStage()
		self.schedule()

	def duplicateItem(self):
		if self.selection:
			self.push()
			self.selection = self.piece.duplicate(self.selection)
			self.rebuildAll()
			self._syncStage()
			self.schedule()

	#: Where each alignment puts the item inside its parent: (axis, share of the free space before it).
	ALIGN = {'Left': ('x', 0.0), 'Centre': ('x', 0.5), 'Right': ('x', 1.0), 'Top': ('y', 0.0), 'Middle': ('y', 0.5), 'Bottom': ('y', 1.0)}

	def alignItem(self, how: str):
		"""Move the selected item to the `how` edge or centre of its parent by setting its geometry `x` or `y` (a share of the parent)."""
		path = self.selection
		node = self.piece.node(path) if path else None
		rect, parent = self.stage.rects.get(path), self.stage.rects.get(path[:-1]) if path else None
		holder = self.piece.node(path[:-1]) if path else None
		if node is None or rect is None or parent is None or not parent.width() or not parent.height():
			self.status.setText('Pick an item inside the dashboard to align')
			return
		if str(holder.get('type') or 'group') not in ('group', 'titled-group'):
			self.status.setText('Only an item in a group has an x and y of its own; a stack, split or switch places it')
			return
		axis, share = self.ALIGN[how]
		size = (rect.width() / parent.width()) if axis == 'x' else (rect.height() / parent.height())
		self._dragged(path, {axis: f'{round((1 - size) * share * 100, 2):g}%'})
		self._dragDone()
	def wrapItem(self):
		"""Put the selected item inside a new group that takes its place on the stage."""
		if not self.selection:
			return
		self.push()
		if self.piece.wrap(self.selection) is None:
			self._dropPush()
			self.status.setText('This item cannot be put in a group (the dashboard itself, or an item kept as written)')
			return
		self.rebuildAll()
		self._syncStage()
		self.schedule()

	def unwrapItem(self):
		"""Replace the selected group by the items inside it."""
		if not self.selection:
			return
		self.push()
		if self.piece.unwrap(self.selection) is None:
			self._dropPush()
			self.status.setText('Only a group with no placement of its own, holding ordinary items, can be taken apart')
			return
		self.rebuildAll()
		self._syncStage()
		self.schedule()

	def resetGeometry(self):
		"""Remove the selected item's `geometry`, so its parent places and sizes it again."""
		node = self.piece.node(self.selection) if self.selection else None
		if node is None or 'geometry' not in node:
			self.status.setText('This item has no geometry to reset')
			return
		self.push()
		model.setField(node, 'geometry', None)
		self.rebuildAll()
		self._syncStage()
		self.schedule()

	def copyItem(self):
		"""Put the selected item on the clipboard as the YAML a `.levity` would hold, so it pastes here, into another Studio, or into a file."""
		raw = self.piece.raw(self.selection) if self.selection else None
		if raw is not None:
			QApplication.clipboard().setText(yaml.safe_dump([copy.deepcopy(raw)], sort_keys=False, allow_unicode=True, width=120))

	def pasteItem(self):
		"""Add the items on the clipboard: inside the selected container at its end, else after the selected item."""
		try:
			data = yaml.safe_load(QApplication.clipboard().text())
		except yaml.YAMLError:
			data = None
		items = data if isinstance(data, list) else [data]
		if not items or not all(isinstance(i, (dict, str)) for i in items):
			self.status.setText('The clipboard does not hold an item.')
			return
		self.push()
		target = self.selection if self.selection is not None else ()
		index = None
		node = self.piece.node(target)
		if node is None or model.opaque(node) or (str(node.get('type')) not in CONTAINERS and model.ITEMS_KEY not in node):
			target, index = target[:-1], (target[-1] + 1 if target else None)
		path = ()
		for n, item in enumerate(items):
			path = self.piece.add(target, copy.deepcopy(item), None if index is None else index + n)
		self.selection = path
		self.rebuildAll()
		self._syncStage()
		self.schedule()

	def _treeMenu(self, at):
		menu = QMenu(self.tree)
		menu.addAction('Copy', self.copyItem, QKeySequence.StandardKey.Copy)
		menu.addAction('Paste', self.pasteItem, QKeySequence.StandardKey.Paste)
		menu.addAction('Duplicate', self.duplicateItem, QKeySequence('Ctrl+D'))
		menu.addAction('Delete', self.deleteItem, QKeySequence.StandardKey.Delete)
		menu.addAction('Select parent', self.selectParent, QKeySequence('Esc'))
		menu.addAction('Select previous item', lambda: self.selectSibling(-1), QKeySequence('['))
		menu.addAction('Select next item', lambda: self.selectSibling(1), QKeySequence(']'))
		menu.addAction('Reset geometry', self.resetGeometry)
		align = menu.addMenu('Align in parent')
		for how in self.ALIGN:
			align.addAction(how, lambda h=how: self.alignItem(h))
		menu.addSeparator()
		menu.addAction('Put in group', self.wrapItem, QKeySequence('Ctrl+G'))
		menu.addAction('Ungroup', self.unwrapItem, QKeySequence('Ctrl+Shift+G'))
		menu.addSeparator()
		menu.addAction('Move freely', self.moveFreely).setEnabled(bool(self._freeable()))
		menu.addAction('Zoom to selection', self.stage.zoomToSelection, QKeySequence('Z'))
		menu.addSeparator()
		menu.addAction('Expand all', lambda: self.foldAll(True))
		menu.addAction('Collapse all', lambda: self.foldAll(False))
		menu.exec(self.tree.viewport().mapToGlobal(at))

	def extractPreset(self, name: Optional[str] = None):
		"""Save the selected item as a preset (written to the Studio's presets folder) and leave a use of it in its place."""
		if not self.selection:
			self.status.setText('Pick an item inside the template to save as a preset')
			return
		if name is None:
			name, ok = QInputDialog.getText(self, 'Save as a preset', 'Name of the new preset')
			if not ok:
				return
		name = re.sub(r'[^\w-]+', '-', name or '').strip('-')
		if not name:
			return
		if name in lib.available():
			self.status.setText(f'There is already a preset called {name}; pick another name')
			return
		self.push()
		try:
			piece = self.piece.extract(self.selection, name)
		except ValueError as e:
			self.history.pop()
			self._updateHistory()
			self.status.setText(str(e))
			return
		path = state.stateDir() / 'presets' / f'{name}.yaml'
		path.parent.mkdir(parents=True, exist_ok=True)
		path.write_text(yaml.safe_dump(piece.asData(), sort_keys=False, allow_unicode=True, width=120))
		lib.clear_cache()
		self.addMenu.addAction(name, lambda n=name: self.addItem(f'preset:{n}'))
		self.rebuildAll()
		self._syncStage()
		self.schedule()
		# Scopes written in the item became a property. What it inherits from an ancestor's `shared:` stays with that ancestor.
		path_ = self.selection or ()
		inherited = sorted({g for i in range(len(path_)) for g in _groupScopes((self.piece.node(path_[:i]) or {}).get('shared'))})
		note = f'; it inherits size groups scoped to {", ".join(inherited)} from a panel around it, which a reused copy does not carry. Move that `shared:` into the item or give the preset its own' if inherited else ''
		self.status.setText(f'Saved {path}; the item is now a use of {name}{note}')

	def deleteItem(self):
		if self.selection:
			self.push()
			self.piece.remove(self.selection)
			self.selection = self.selection[:-1]
			self.rebuildAll()
			self._syncStage()
			self.schedule()

	def moveItem(self, by: int):
		if self.selection:
			self.push()
			self.selection = self.piece.move(self.selection, by)
			self.rebuildAll()
			self._syncStage()
			self.schedule()

	def relocateItem(self, path: tuple, parent: tuple, index: int):
		"""A row was dropped: move the item there when the target can hold it."""
		if not model.holds(self.piece.node(parent)):
			self.status.setText('That item cannot hold others.')
			return
		self.push()
		new = self.piece.relocate(path, parent, None if index < 0 else index)
		if new is None:
			self.history.pop()
			self._updateHistory()
			return
		self.selection = new
		self.rebuildAll()
		self._syncStage()
		self.schedule()

	def editField(self, field: str, value: Any):
		"""A field of the selected item changed."""
		node = self.piece.node(self.selection) if self.selection is not None else None
		if node is None and not (field == '=' and self.selection and isinstance(self.piece.raw(self.selection), str)) and not field.startswith('#'):
			return
		# A slider sends a value for every step of a drag: those are one undo step.
		now, last = time.monotonic(), self._lastEdit
		slides = not isinstance(value, bool) and (isinstance(value, (int, float)) or field.endswith('.icon') and isinstance(value, dict))
		if not slides or last is None or last[:2] != (field, self.selection) or now - last[2] > 0.8 or not self.history:
			self.push()
		self._lastEdit = (field, self.selection, now)
		if field in ('#theme', '#vars'):
			extras = {k: v for k, v in (self.piece.root or {}).items() if k != model.ITEMS_KEY}
			key = field[1:]
			if value in (None, '', {}):
				extras.pop(key, None)
			else:
				extras[key] = value
			self.piece.setRoot(extras)
		elif field.startswith('#theme.'):
			extras = {k: v for k, v in (self.piece.root or {}).items() if k != model.ITEMS_KEY}
			inline = dict(extras.get('theme') or {})
			part = field.split('.', 1)[1]
			if value in (None, '', {}):
				inline.pop(part, None)
			else:
				inline[part] = value
			extras['theme'] = inline
			self.piece.setRoot(extras)
		elif field == '#root':
			extras = {k: v for k, v in (self.piece.root or {}).items() if k != model.ITEMS_KEY}
			kept = {k: v for k, v in extras.items() if k in ('vars', 'theme')}
			kept.update(value or {})
			self.piece.setRoot(kept)
		elif field == '=':
			if value in (None, ''):
				self.history.pop()
				return
			self.piece.node(self.selection[:-1])[model.ITEMS_KEY][self.selection[-1]] = copy.deepcopy(value)
			self.rebuildTree()
		elif field == '*':
			self._replaceRest(node, value or {})
		elif field == 'type':
			node['type'] = value or node.get('type')
			if node['type'] in CONTAINERS:
				node.setdefault(model.ITEMS_KEY, [])
			self.rebuildTree()
			self.itemTab.load(self.selection)
		else:
			model.setField(node, field, value if value not in ('', None) else None)
			if field == 'name':
				self.rebuildTree()
		self.afterEdit()

	def _replaceRest(self, node: dict, rest: dict):
		"""Swap the fields the popover holds for the ones it now reports; the fields the Item tab owns stay."""
		owned = {p: model.getField(node, p) for p in OWNED_PATHS}
		for k in [k for k in node if k not in OWNED]:
			del node[k]
		for k, v in rest.items():
			if k not in OWNED:
				node[k] = copy.deepcopy(v)
		for p, v in owned.items():
			if v is not None:
				model.setField(node, p, v)

	def _dragged(self, path: tuple, geometry: dict):
		node = self.piece.node(path)
		if node is None:
			return
		if not getattr(self, '_dragPushed', False):
			self.push()
			self._dragPushed = True
		for k, v in geometry.items():
			model.setField(node, f'geometry.{k}', v)
		self._syncGeometryRows(node)
		self.refreshYaml()
		self.timer.start()

	def _dragDone(self):
		self._dragPushed = False
		self.timer.start(40)

	def _syncGeometryRows(self, node: dict):
		for field, _, _ in GEOMETRY:
			row = self.itemTab.rows.get(field)
			if row is not None:
				row.show_(model.getField(node, field), None)

	def afterEdit(self):
		self.rebuildTree()
		self.refreshYaml()
		self.instanceTab.sync()
		self.schedule()

	# bindings

	def bindMenu(self, field: str, anchor: QWidget):
		node = self.piece.node(self.selection)
		if node is None:
			return
		kind, compatible = BINDABLE.get(field, ('text', ('text',)))
		menu = QMenu(anchor)
		fits = [s for s in self.piece.props.values() if s.type in compatible]
		for spec in fits:
			menu.addAction(f'${spec.name}', lambda s=spec: self.bind(field, s.name))
		if fits:
			menu.addSeparator()
		menu.addAction('New property from this field…', lambda: self.newPropFrom(field, kind))
		menu.exec(anchor.mapToGlobal(anchor.rect().bottomLeft()))

	def bind(self, field: str, name: str):
		node = self.piece.node(self.selection)
		self.push()
		model.setField(node, field, f'${name}')
		self.itemTab.load(self.selection)
		self.afterEdit()

	def unbind(self, field: str):
		node = self.piece.node(self.selection)
		current = model.getField(node, field)
		name = model.wholeRef(current) if isinstance(current, str) else None
		self.push()
		spec = self.piece.props.get(name) if name else None
		model.setField(node, field, copy.deepcopy(spec.default) if spec else None)
		self.itemTab.load(self.selection)
		self.afterEdit()

	def newPropFrom(self, field: str, kind: str):
		node = self.piece.node(self.selection)
		current = model.getField(node, field)
		last = field.split('.')[-1]
		name, ok = QInputDialog.getText(self, 'New property', 'Name', text=self.piece.uniqueName(last))
		if not ok or not name.strip():
			return
		self.push()
		name = self.piece.uniqueName(name.strip())
		default = current if current is not None else FIELD_DEFAULTS.get(field, PROP_DEFAULTS.get(kind, ''))
		spec = model.PropSpec(name, kind, default)
		self.piece.props[name] = spec
		model.setField(node, field, f'${name}')
		self.propsTab.load()
		self.instanceTab.load()
		self.itemTab.load(self.selection)
		self.afterEdit()

	# properties

	def addProp(self, kind: str):
		self.push()
		name = self.piece.uniqueName(kind)
		self.piece.props[name] = model.PropSpec(name, kind, PROP_DEFAULTS[kind])
		self.propsTab.load()
		self.instanceTab.load()
		self.refreshYaml()

	def propChanged(self, name: str):
		spec = self.piece.props.get(name)
		if spec is not None:
			self.history.append((self.piece.copy(), dict(self.given)))
			self.future.clear()
			self._updateHistory()
		self.instanceTab.sync()
		self.refreshYaml()
		self.schedule()

	def removeProp(self, name: str):
		self.push()
		self.piece.drop(name)
		self.given.pop(name, None)
		self.propsTab.load()
		self.instanceTab.load()
		self.itemTab.load(self.selection)
		self.afterEdit()

	def renameProp(self, old: str, new: str):
		new = self.piece.uniqueName(new) if new in self.piece.props else new
		self.push()
		self.piece.rename(old, new)
		if old in self.given:
			self.given[new] = self.given.pop(old)
		self.propsTab.load()
		self.instanceTab.load()
		self.itemTab.load(self.selection)
		self.afterEdit()

	def retypeProp(self, name: str):
		spec = self.piece.props[name]
		spec.default = copy.deepcopy(PROP_DEFAULTS[spec.type])
		self.given.pop(name, None)
		self.propsTab.load()
		self.instanceTab.load()
		self.afterEdit()

	def setGiven(self, name: str, value: Any):
		spec = self.piece.props.get(name)
		if spec is None:
			return
		if value == spec.default:
			self.given.pop(name, None)
		else:
			self.given[name] = value
		self.instanceTab.refresh()
		self.schedule()

	def setUseField(self, field: str, value: Any):
		model.setField(self.fields, field, value)
		self.instanceTab.refresh()
		self.schedule()

	def resetGiven(self, name: str):
		self.given.pop(name, None)
		self.instanceTab.sync()
		self.schedule()

	# drawing

	def schedule(self):
		self.timer.start()

	def stageSize(self) -> Tuple[int, int]:
		return STAGES[self.stageBox.currentText()]

	def redraw(self):
		if self._busy:
			return self.schedule()
		self.timer.stop()
		problems = self.piece.problems(self.given)
		self.engine.resize(self.stageSize())
		items, names = self._document()
		self._busy = True
		try:
			image, rects = self.engine.render(items, names, self.piece.root) if self.piece.root else self.engine.render(items, names)
		except Exception as e:  # noqa: BLE001 - a bad preset must not close the builder
			self.status.setText(f'The preview failed: {type(e).__name__}: {e}')
			return
		finally:
			self._busy = False
		self.stage.show_(image, rects)
		self._layers = None
		self.stage.setMarks([])
		self.groupsTab.load(getattr(self.engine, "groups", []))
		self._syncThemePicker()
		self._syncStage()
		self.status.setText(('; '.join(problems) + '. ') if problems else '')
		self.refreshYaml()

	# pieces moved by hand

	def _pieceBar(self) -> QHBoxLayout:
		"""Free placement, zoom, the preview's time of day and the change report."""
		row = QHBoxLayout()
		row.setContentsMargins(8, 0, 8, 0)

		def button(text, fn, tip=''):
			b = QPushButton(text)
			b.setToolTip(tip)
			b.clicked.connect(lambda _=False: fn())
			row.addWidget(b)
			return b

		self.freeButton = button('Move freely', self.moveFreely, 'Turn the selected stack into items you can drag anywhere')
		button('Zoom to selection', lambda: self.stage.zoomToSelection(), 'Z')
		row.addSpacing(16)
		row.addWidget(QLabel('Time'))
		for text in pieces.TIMES:
			button(text, lambda t=text: self.setTime(t))
		self.timeBox = QLineEdit()
		self.timeBox.setPlaceholderText('any time')
		self.timeBox.setMaximumWidth(100)
		self.timeBox.returnPressed.connect(lambda: self.setTime(self.timeBox.text()))
		row.addWidget(self.timeBox)
		row.addStretch(1)
		self.skipGraphs = QCheckBox('Skip graphs')
		self.skipGraphs.setToolTip('Leave graphs, maps and polar plots out of the preview, so it redraws quickly. The file is not changed.')
		self.skipGraphs.toggled.connect(lambda _: self.schedule())
		row.addWidget(self.skipGraphs)
		button('Copy changes', self.copyChanges, 'Only what changed since the file was opened')
		# Pictures for dragging, ink boxes and stack sizes are made once the window is idle after a selection.
		self._ready = QTimer(self)
		self._ready.setSingleShot(True)
		self._ready.setInterval(10)
		self._ready.timeout.connect(self._prepare)
		self._layers: Optional[tuple] = None
		self._busy = False
		self._stackCache: Dict[str, dict] = {}
		self.original: Optional[model.Piece] = None
		return row

	def _document(self, piece: Optional[model.Piece] = None) -> Tuple[List[dict], Dict[str, tuple]]:
		items, names = previewDocument(piece or self.piece, self.given, self.fields)
		return (withoutSlow(items) if self.skipGraphs.isChecked() else items), names

	def setTime(self, text: str):
		if not hasattr(self.engine, 'setTime') or not self.engine.setTime(text):
			self.status.setText(f'Not a time: {text}')
			return
		self.redraw()

	def showPiece(self, name: str):
		"""Draw now, select the item called `name` and zoom the stage to it."""
		self.redraw()
		QApplication.processEvents()
		for path, node in self.piece.walk():
			if node.get('name') == name:
				self.select(path)
				self.stage.zoomToSelection()
				self.stage.setFocus()
				return

	def _inks(self) -> Dict[tuple, QRectF]:
		"""The ink boxes of the pieces around the selection: every named or leaf item under its two nearest containers."""
		if not hasattr(self.engine, 'inkRect') or not self.selection:
			return {}
		top = self.selection[:max(1, len(self.selection) - 2)]
		near = self.piece.walk()
		paths = [p for p, n in near if p and (p == self.selection or not n.get(model.ITEMS_KEY)) and (p[:len(top)] == top or (len(p) <= 3 and p[:1] == top[:1]))]
		found = {p: self.engine.inkRect(p) for p in paths[:24]}
		return {p: r for p, r in found.items() if r is not None}

	def _prepare(self):
		if not hasattr(self.engine, 'dragLayers') or self.selection is None or self.stage.image is None or self.stage._drag is not None or self.timer.isActive():
			return
		if self._busy:
			return self._ready.start(200)
		for p, r in self._inks().items():
			self.stage.ink[p] = r
		if self.selection and (self.stage.movable or self.stage.stacked):
			self._layers = (self.selection, self.engine.dragLayers(self.selection))
		for path in pieces.stacksUnder(self.piece, self.selection)[:2] if self.selection else []:
			self._stackRects(path)
		self.stage.update()

	def _freeable(self) -> List[tuple]:
		if self.selection is None:
			return []
		outer = pieces.outerStack(self.piece, self.selection)
		if outer is not None:
			return [outer]
		return pieces.stacksUnder(self.piece, self.selection) if self.selection else []

	def _stackRects(self, path: tuple) -> Dict[tuple, tuple]:
		"""Where the stack's pieces go when freed: their boxes now, widened for a `format-hint` list to hold the box it
		gets at a one-digit hour and at a two-digit one."""
		key = repr((self.piece.dashboard(), path, getattr(self.engine, 'time', ''), self.engine.size))
		if key in self._stackCache:
			return self._stackCache[key]
		leaves = pieces.leaves(self.piece, path)
		rects = {p: QRectF(self.stage.rects[p]) for p in [path, *leaves] if p in self.stage.rects}
		hinted = [p for p in leaves if isinstance((self.piece.node(p) or {}).get('format-hint'), list)]
		if hinted and getattr(self.engine, 'time', ''):
			now = self.engine.time
			busy, self._busy = self._busy, True  # settling runs the event loop
			try:
				for text in pieces.HINT_TIMES:
					self.engine.setTime(text)
					for p, box in self.engine.boxes(hinted).items():
						rects[p] = rects[p].united(box)
				self.engine.setTime(now)
			finally:
				self._busy = busy
		if path[:-1] in self.stage.rects:
			rects[path[:-1]] = QRectF(self.stage.rects[path[:-1]])
		out = {p: (r.x(), r.y(), r.width(), r.height()) for p, r in rects.items()}
		self._stackCache[key] = out
		return out

	def _free(self, path: tuple) -> Optional[Dict[tuple, tuple]]:
		"""Flatten one stack (no undo step of its own) and carry the stage's boxes over to the new paths."""
		try:
			rects = self._stackRects(path)
			moved = pieces.flatten(self.piece, path, rects)
		except ValueError as e:
			self.status.setText(str(e))
			return None
		boxes = {**self.stage.rects, **{p: QRectF(*rects[p]) for p in moved}}
		self.stage.rects, self.stage.ink = pieces.carried(boxes, path, moved), pieces.carried(self.stage.ink, path, moved)
		return moved

	def moveFreely(self):
		stacks = self._freeable()
		if not stacks:
			self.status.setText('Pick a stack, or an item inside one')
			return
		self.redraw()
		self.push()
		done = None
		for path in reversed(stacks):  # freeing one moves the paths of the items after it
			moved = self._free(path)
			if moved is not None:
				done = moved.get(self.selection, path if path in self.stage.rects else path[:-1])
		if done is None:
			self._dropPush()
			return
		self.selection = done
		self.rebuildAll()
		self.redraw()
		self.status.setText('The pieces are free: drag them anywhere. Undo puts the stack back.')

	def _dragStarted(self):
		"""The first movement of a drag: take the pictures, and free the stack that places the item."""
		layers = None
		if hasattr(self.engine, 'dragLayers'):
			layers = self._layers[1] if self._layers and self._layers[0] == self.selection else self.engine.dragLayers(self.selection)
		box = QRectF(self.stage.rects[self.selection])
		if self.stage.stacked:
			stack = pieces.outerStack(self.piece, self.selection[:-1])
			self.push()
			moved = self._free(stack)
			if moved is None or self.selection not in moved:
				self._dropPush()
				return
			self._dragPushed = True
			self.selection = self.stage.path = moved[self.selection]
			self.stage.stacked, self.stage.movable = False, True
			box = QRectF(self.stage.rects[self.selection])
			self.rebuildAll()
			self.status.setText('The stack was freed so this piece can move. One Undo puts both back.')
		if layers is not None:
			self.stage.layers = (*layers, box)

	def changeText(self) -> str:
		if self.original is None:
			return 'Nothing changed.'
		ink = {}
		for path in pieces.changedPaths(self.original, self.piece):
			if hasattr(self.engine, 'inkRect') and (r := self.engine.inkRect(path)) is not None:
				ink[path] = (r.x(), r.y(), r.width(), r.height())
		at = getattr(self.engine, 'time', '')
		size = '{}x{}'.format(*self.stageSize())
		return (f'# ink boxes in px of a {size} board at {at}\n' if at else '') + pieces.changes(self.original, self.piece, ink)

	def copyChanges(self):
		text = self.changeText()
		QApplication.clipboard().setText(text)
		self.changesWindow = QPlainTextEdit(self)
		self.changesWindow.setWindowFlag(Qt.WindowType.Window)
		self.changesWindow.setWindowTitle('Changes (copied)')
		self.changesWindow.setReadOnly(True)
		self.changesWindow.setPlainText(text)
		self.changesWindow.resize(640, 520)
		self.changesWindow.show()
		self.status.setText('Copied the changes')

	def refreshYaml(self):
		piece = self.piece
		if piece.root is not None:
			# The patch costs a moment on a big dashboard, so it is made only while the tab is in view.
			if self.tabs.currentWidget() is self.yamlView:
				patched = self.dashboardPatch()
				self.yamlView.setPlainText(patched.text if patched.exact else f'# Rewritten in full on Save: {patched.why}\n{patched.text}')
			self._title()
			return
		self.yamlView.setPlainText(
			f'# {piece.name}.yaml\n{self.presetText()}\n# What the dashboard sees for the instance on the Instance tab:\n'
			+ yaml.safe_dump([piece.expanded(self.given)], sort_keys=False, allow_unicode=True, width=120))
		self.instanceTab.refresh()

	def setLight(self, on: bool):
		self.themeButton.setText('Dark' if on else 'Light')
		self.light = on
		theme = THEMES['light' if on else 'dark']
		app = QApplication.instance()
		app.setPalette(themePalette(theme))
		app.setStyleSheet(themeSheet(theme))
		editors.MUTED = theme['muted']

	def closeEvent(self, event):
		self.timer.stop()
		super().closeEvent(event)
