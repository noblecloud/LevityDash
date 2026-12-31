#!/usr/bin/env python
"""Dev-only desktop playground for the live ice and lava numbers: the preview on the left, every knob on the right.

    python src/LevityDash/devtools/lava_quick/playground.py
    python src/LevityDash/devtools/lava_quick/playground.py --shot out.png [--mode ice|lava] [--text 14°] [--ground grid] [--font Outfit]
    python src/LevityDash/devtools/lava_quick/playground.py --selftest

It needs neither the board nor the rest of the app, and writes only to a temporary folder and to files you save. `--ground` takes night,
sunset, day, grid, colour, a colour such as `#336699`, or the path of a picture.

The defaults are read from `Ice.qml`, `Lava.qml` and the signature of `freeze()`, so they follow the look when it changes. Live knobs only
set a property; the others bake new pictures in one background thread and keep the old number on screen until they are ready.
"""
import argparse
import atexit
import inspect
import os
import random
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import traceback
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
os.environ.setdefault('QML_DISABLE_DISK_CACHE', '1')
os.environ.setdefault('QSG_RHI_DISABLE_SHADER_DISK_CACHE', '1')

from PySide6.QtCore import QObject, QPoint, QRect, QRegularExpression, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QFontDatabase, QImage, QPainter, QRegularExpressionValidator, QVector2D, QVector4D
from PySide6.QtQuick import QQuickItem, QQuickView
from PySide6.QtWidgets import (
	QApplication, QButtonGroup, QCheckBox, QColorDialog, QComboBox, QFileDialog, QFrame, QHBoxLayout, QLabel, QLineEdit, QPushButton,
	QRadioButton, QScrollArea, QSlider, QSplitter, QVBoxLayout, QWidget,
)

import bake
from freeze import freeze, weather

def _states():
	"""The Qt-free state model by path: importing LevityDash would make the app's singleton, not wanted here."""
	import importlib.util
	target = HERE.parents[1] / 'lib' / 'ui' / 'thermal_state.py'
	made = importlib.util.spec_from_file_location('levity_thermal_state', target)
	module = importlib.util.module_from_spec(made)
	sys.modules[made.name] = module
	made.loader.exec_module(module)
	return module


thermal = _states()
stateAt = thermal.stateAt

MODES = 'ice', 'lava', 'stone'
TEXT = {'ice': '14°', 'lava': '98°', 'stone': '62°'}
AXES = {'ice': dict(bake.COLD), 'lava': dict(bake.HOT), 'stone': dict(bake.HOT)}
GROUNDS = {'night': 'Night', 'sunset': 'Sunset', 'day': 'Bright day', 'grid': 'Black grid, white lines', 'colour': 'Plain colour', 'picture': 'Picture from disk'}
ALLO = str(bake.FONT)
STONE_BAKE_TEMP = 26.0       # the playground's stone pictures carry the ice of 26 F: the layers are tuned live
CHANNELS = ('molten', 'crust', 'matte', 'damp', 'beads', 'drip', 'rime', 'crackWiden', 'skin', 'core', 'clarity', 'thaw')

#: freeze() arguments: label, lowest, highest.
BAKED = {'melted': ('melted', 0, 2), 'rounded': ('rounded', 0, 3), 'thaw': ('thaw', 0, 1), 'chips': ('chips', 0, 3), 'chipSize': ('chip size', 0.1, 1.5), 'cracks': ('cracks', 0, 3), 'roots': ('roots', 0, 4), 'wander': ('wander', 0, 2)}
#: Live properties of the QML items.
LIVE = {
	'ice': {
		'veins': ('veins', 0, 1), 'cracks': ('crack strength', 0, 1), 'powder': ('powder', 0, 1), 'rim': ('white edges', 0, 1), 'bevel': ('round front edge', 0, 0.14), 'gloss': ('edge shine', 0, 2), 'shade': ('underside shade', 0, 1.5), 'inner': ('light inside', 0, 1), 'wet': ('wet', 0, 1), 'clear': ('clear', 0, 1), 'pale': ('pale', 0, 1),
		'frost': ('frost', 0, 1), 'ferns': ('ferns', 0, 1), 'edge': ('edge light', 0, 1), 'edgeColour': ('edge colour', None, None), 'bend': ('bend', 0, 0.12),
		'deep.x': ('deep: sideways', -0.12, 0.12), 'deep.y': ('deep: up / down', -0.12, 0.12),
	},
	'lava': {
		'edge': ('edge light', 0, 1), 'edgeColour': ('edge colour', None, None), 'relief': ('relief', 0, 2), 'churn': ('boil speed', 0, 3), 'billow': ('billow', 0, 2), 'rays': ('ray strength', 0, 1.5), 'rayContrast': ('ray contrast', 0.5, 5), 'rayLength': ('ray length', 0.05, 3), 'rayFine': ('ray thinness', 0, 1), 'shimmer': ('shimmer', 0, 0.12),
		'heat': ('heat', 0, 1.5), 'period': ('drip period, s', 2, 10), 'rest': ('drip rest, s', 0, 60),
	},
	'stone': {
		'relief': ('relief', 0, 2), 'beadScale': ('bead scale', 0.5, 8), 'reach': ('frost reach', 0, 2), 'moss': ('moss', 0, 0.6), 'stoneScale': ('stone scale', 0.5, 4), 'shimmer': ('shimmer', 0, 0.12),
		'darkColour': ('dark basalt', None, None), 'lightColour': ('light grey', None, None), 'edgeColour': ('ice edge colour', None, None),
	},
}


def freezeDefaults() -> dict:
	parameters = inspect.signature(freeze).parameters
	return {name: parameters[name].default for name in BAKED if name in parameters}


class Baker(QObject):
	"""One background thread that bakes the latest request of each mode; whatever was asked for in between is never made."""
	done = Signal(object)

	def __init__(self, folder: Path):
		super().__init__()
		self.folder, self.count = folder, 0
		self.waiting, self.busy, self.stopping = {}, False, False
		self.changed = threading.Condition()
		self.thread = threading.Thread(target=self.run, daemon=True)
		self.thread.start()

	def ask(self, job: dict):
		with self.changed:
			self.waiting[job['mode']] = job
			self.changed.notify()

	def idle(self) -> bool:
		with self.changed:
			return not self.waiting and not self.busy

	def stop(self):
		with self.changed:
			self.stopping = True
			self.waiting.clear()
			self.changed.notify()
		self.thread.join(20)

	def run(self):
		while True:
			with self.changed:
				self.changed.wait_for(lambda: self.waiting or self.stopping)
				if self.stopping:
					return
				job = self.waiting.pop(next(iter(self.waiting)))
				self.busy = True
			try:
				result = self.make(job)
			except Exception as error:
				traceback.print_exc()
				result = {**job, 'error': f'{type(error).__name__}: {error}'}
			self.done.emit(result)
			with self.changed:
				self.busy = False

	def make(self, job: dict) -> dict:
		times, start, hang = {}, time.perf_counter(), []
		if job['mode'] == 'ice':
			pictures = freeze(job['text'], job['axes'], job['font'], times=times, **job['freeze'])
		elif job['mode'] == 'stone':
			pictures = bake.stonepictures(job['text'], (STONE_BAKE_TEMP - 32) / 1.8, times=times, axes=job['axes'], path=job['font'])
		else:
			shape, light, hang = bake.bake(job['text'], times, axes=job['axes'], path=job['font'])
			pictures = {'shape': shape, 'light': light, 'rays': bake.rays(shape)}
		self.count += 1
		out = self.folder / f'{self.count:05d}'
		out.mkdir()
		saving = time.perf_counter()
		for name, picture in pictures.items():
			if not picture.save(str(out / f'{name}.png'), 'PNG', 90):       # lossless, lightly packed: these are thrown away soon
				raise OSError(f'could not write {name}.png')
		times['save'] = round((time.perf_counter() - saving) * 1000)
		total = round((time.perf_counter() - start) * 1000)
		if (rest := total - sum(times.values())) > 5:
			times['other'] = rest
		wide = sum(bake.glyph(c, job['axes'], job['font'])[2] for c in job['text']) > bake.WIDTH           # advances are in samples
		return {**job, 'folder': out, 'hang': hang, 'times': times, 'total': total, 'wide': wide}


class Slider(QWidget):
	"""A named slider over a range of floats. `value` is exact: the default is not rounded to a slider step."""
	changed = Signal(float)
	STEPS = 1000

	def __init__(self, label: str, low: float, high: float, default: float, whole=False):
		super().__init__()
		self.default = float(default)
		self.low, self.high = min(low, self.default), max(high, self.default)
		self.whole = whole
		row = QHBoxLayout(self)
		row.setContentsMargins(0, 0, 0, 0)
		name = QLabel(label)
		name.setFixedWidth(112)
		self.slider = QSlider(Qt.Orientation.Horizontal)
		self.slider.setRange(*((int(self.low), int(self.high)) if whole else (0, self.STEPS)))
		self.number = QLabel()
		self.number.setFixedWidth(52)
		self.number.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
		for widget in (name, self.slider, self.number):
			row.addWidget(widget)
		self.set(self.default)
		self.slider.valueChanged.connect(self.moved)

	def moved(self, position: int):
		self.value = float(position) if self.whole else round(self.low + (self.high - self.low) * position / self.STEPS, 4)
		self.write()
		self.changed.emit(self.value)

	def set(self, value: float):
		"""Puts the slider at `value` without announcing it."""
		self.value = float(value)
		self.slider.blockSignals(True)
		self.slider.setValue(round(value) if self.whole else round((value - self.low) / (self.high - self.low) * self.STEPS))
		self.slider.blockSignals(False)
		self.write()

	def write(self):
		self.number.setText(plain(self.value) if self.whole else f'{self.value:.3f}' if self.high - self.low < 1 else f'{self.value:.2f}')


class Swatch(QPushButton):
	"""A button that shows a colour and asks for another."""
	changed = Signal(QColor)

	def __init__(self, default: QColor):
		super().__init__()
		self.default = QColor(default)
		self.set(default)
		self.clicked.connect(self.choose)

	def set(self, colour: QColor):
		self.value = QColor(colour)
		self.setText(self.value.name())
		ink = 'black' if self.value.lightnessF() > 0.55 else 'white'
		self.setStyleSheet(f'background: {self.value.name()}; color: {ink}; padding: 3px;')

	def pick(self, colour: QColor):
		self.set(colour)
		self.changed.emit(self.value)

	def choose(self):
		colour = QColorDialog.getColor(self.value, self)
		if colour.isValid():
			self.pick(colour)


def version() -> str:
	"""The commit these files come from, so that settings can be read against the right defaults."""
	try:
		return subprocess.run(['git', '-C', str(HERE), 'rev-parse', '--short', 'HEAD'], capture_output=True, text=True, timeout=5, check=True).stdout.strip()
	except (OSError, subprocess.SubprocessError):
		return 'an unknown version'


def plain(value) -> str:
	"""A value as it reads in the copied settings."""
	if isinstance(value, QColor):
		return f"'{value.name()}'"
	if isinstance(value, (list, tuple)):
		return '[' + ', '.join(plain(v) for v in value) + ']'
	if isinstance(value, float):
		return f'{round(value, 4):g}'
	return str(value)


class Playground(QWidget):
	def __init__(self, folder: Path):
		super().__init__()
		self.setWindowTitle('Ice and lava playground')
		self.folder = folder
		self.warnings, self.errors = [], []
		self.submitted = 0
		self.mode = 'ice'
		self.stoneTemp = 62.0
		self.stonePin = None
		self.pinValue = 0.5
		self.sweeping = False
		self.sweepT0 = 0.0
		# Files are registered on this thread, before the baker may ask for them.
		files = [ALLO] + [str(p) for p in sorted((HERE / 'fonts').glob('*.ttf'))]
		installed = [f for f in QFontDatabase.families() if not f.startswith('.')]
		for path in files:
			bake._fontId(path)
		self.fonts = [('Allo', ALLO)] + [(f'{Path(p).stem} (./fonts)', p) for p in files[1:]] + [(f, f) for f in installed]
		self.text = dict(TEXT)
		self.fontPath = {m: ALLO for m in MODES}
		self.axes = {m: {k: AXES[m][k] for k in ('wght', 'ROND')} for m in MODES}
		self.frozen = freezeDefaults()
		self.seed = None
		self.wanted, self.asked, self.current, self.timing, self.problem = {}, {}, {}, {}, {}
		self.stamps = []

		self.view = QQuickView()
		self.view.setResizeMode(QQuickView.ResizeMode.SizeRootObjectToView)
		self.view.engine().warnings.connect(lambda found: self.warnings.extend(w.toString() for w in found))
		blank = self.blank()
		self.view.setInitialProperties({'iceBaked': blank, 'lavaBaked': blank, 'stoneBaked': blank})
		self.view.setSource(QUrl.fromLocalFile(str(HERE / 'playground.qml')))
		if self.view.status() != QQuickView.Status.Ready:
			raise SystemExit('QML errors:\n' + '\n'.join(e.toString() for e in self.view.errors()))
		self.root = self.view.rootObject()
		self.items = {m: self.root.findChild(QQuickItem, m) for m in MODES}
		self.defaults = {m: self.readDefaults(m) for m in MODES}
		self.plainDefault = QColor(self.root.property('plain'))

		self.baker = Baker(folder)
		self.baker.done.connect(self.arrived, Qt.ConnectionType.QueuedConnection)
		self.debounce = QTimer(self, singleShot=True, interval=200)
		self.debounce.timeout.connect(self.submit)
		self.view.frameSwapped.connect(self.frame, Qt.ConnectionType.QueuedConnection)
		self.build()
		self.sweepTimer = QTimer(self, interval=33)
		self.sweepTimer.timeout.connect(self.sweepStep)
		self.updateStoneState()
		self.ticker = QTimer(self, interval=1000)
		self.ticker.timeout.connect(self.status)
		self.ticker.start()
		self.setMode('ice')

	def blank(self) -> str:
		"""Black stand-ins so both items can be made, and their defaults read, before anything is baked."""
		out = self.folder / 'blank'
		out.mkdir()
		picture = QImage(4, 4, QImage.Format.Format_RGB888)
		picture.fill(0)
		for name in ('shape', 'light', 'rays', 'veins', 'lens', 'breaks', 'stoneseams', 'iceshape', 'icelight'):
			picture.save(str(out / f'{name}.png'))
		return QUrl.fromLocalFile(str(out)).toString()

	def readDefaults(self, mode: str) -> dict:
		found, item = {}, self.items[mode]
		for name in LIVE[mode]:
			value = item.property(name.split('.')[0])
			if value is None:
				print(f'{mode}: the QML item has no property {name!r}; its control is left out', file=sys.stderr)
			elif '.' in name:
				found[name] = round(getattr(value, name[-1])(), 6)
			else:
				found[name] = QColor(value) if isinstance(value, QColor) else float(value)
		return found

	# -- the window

	def build(self):
		panel = QWidget()
		column = QVBoxLayout(panel)

		def heading(text, parent=column):
			label = QLabel(f'<b>{text}</b>')
			label.setContentsMargins(0, 8, 0, 0)
			parent.addWidget(label)

		def row(*widgets, parent=column):
			line = QHBoxLayout()
			for widget in widgets:
				line.addWidget(widget)
			parent.addLayout(line)

		def button(text, do):
			made = QPushButton(text)
			made.clicked.connect(lambda: do())
			return made

		self.radios = {'ice': QRadioButton('Ice'), 'lava': QRadioButton('Lava'), 'stone': QRadioButton('Stone')}
		group = QButtonGroup(self)
		for mode, radio in self.radios.items():
			group.addButton(radio)
			radio.toggled.connect(lambda on, mode=mode: on and self.setMode(mode))
		self.field = QLineEdit()
		self.field.setMaxLength(4)
		self.field.setValidator(QRegularExpressionValidator(QRegularExpression('[0-9°\\-]{0,4}')))
		self.field.textChanged.connect(self.setText_)
		row(*self.radios.values(), self.field)

		heading('Font')
		self.fontBox = QComboBox()
		self.fontBox.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
		self.fontBox.setMinimumContentsLength(20)
		for label, path in self.fonts:
			self.fontBox.addItem(label, path)
		self.fontBox.currentIndexChanged.connect(self.setFont_)
		column.addWidget(self.fontBox)
		self.axisSliders = {}
		for axis, low, high in (('wght', 100, 900), ('ROND', 0, 100)):
			slider = self.axisSliders[axis] = Slider({'wght': 'weight (wght)', 'ROND': 'round (ROND)'}[axis], low, high, AXES['ice'][axis], whole=True)
			slider.changed.connect(lambda value, axis=axis: self.setAxis(axis, value))
			column.addWidget(slider)

		self.boxes, self.live = {}, {m: {} for m in MODES}
		for mode in MODES:
			box = self.boxes[mode] = QWidget()
			inner = QVBoxLayout(box)
			inner.setContentsMargins(0, 0, 0, 0)
			if mode == 'ice':
				heading('Baked (takes a moment)', inner)
				self.bakedSliders = {}
				for name, default in self.frozen.items():
					label, low, high = BAKED[name]
					slider = self.bakedSliders[name] = Slider(label, low, high, default)
					slider.changed.connect(lambda value: self.want())
					inner.addWidget(slider)
				self.breakButton = button('Break it differently', self.breakAnew)
				self.ownButton = button("The number's own", lambda: self.breakAnew(own=True))
				row(self.breakButton, self.ownButton, parent=inner)
				self.weatherButton = button('Set for this temperature (°F)', self.followNumber)
				self.weatherButton.setToolTip('Moves the sliders to the look the number calls for: sharp and frosty when bitter, round and dripping near freezing')
				inner.addWidget(self.weatherButton)
			if mode == 'stone':
				heading('Stone', inner)
				self.tempSlider = Slider('temperature, °F', -10, 110, 62.0)
				self.tempSlider.changed.connect(self.setTemp)
				inner.addWidget(self.tempSlider)
				self.channelLabel = QLabel()
				self.channelLabel.setWordWrap(True)
				self.channelLabel.setStyleSheet('font-family: monospace; font-size: 11px;')
				inner.addWidget(self.channelLabel)
				self.sweepButton = button('Sweep 98 → 10 → 98 (24 s)', self.toggleSweep)
				inner.addWidget(self.sweepButton)
				self.pinBox = QComboBox()
				self.pinBox.addItem('pin: off', '')
				for channel in ('damp', 'beads', 'rime', 'skin', 'core'):
					self.pinBox.addItem(f'pin: {channel}', channel)
				self.pinBox.currentIndexChanged.connect(lambda index: self.setPin(self.pinBox.itemData(index)))
				inner.addWidget(self.pinBox)
				self.pinSlider = Slider('pinned value', 0, 1, 0.5)
				self.pinSlider.changed.connect(self.setPinValue)
				inner.addWidget(self.pinSlider)
			heading('Live', inner)
			for name, default in self.defaults[mode].items():
				label, low, high = LIVE[mode][name]
				if isinstance(default, QColor):
					control = Swatch(default)
					line = QHBoxLayout()
					caption = QLabel(label)
					caption.setFixedWidth(112)
					line.addWidget(caption)
					line.addWidget(control, 1)
					inner.addLayout(line)
				else:
					control = Slider(label, low, high, default)
					inner.addWidget(control)
				control.changed.connect(lambda value, mode=mode, name=name: self.apply(mode, name))
				self.live[mode][name] = control
			if mode == 'lava':
				self.playButton = button('Pause', self.togglePlay)
				inner.addWidget(self.playButton)
			column.addWidget(box)

		heading('Ground')
		self.groundBox = QComboBox()
		for key, label in GROUNDS.items():
			self.groundBox.addItem(label, key)
		self.groundBox.activated.connect(lambda index: self.setGround(self.groundBox.itemData(index), ask=True))
		column.addWidget(self.groundBox)
		self.colour = Swatch(self.plainDefault)
		self.colour.changed.connect(lambda colour: (self.root.setProperty('plain', colour), self.setGround('colour')))
		row(self.colour, button('Picture...', self.choosePicture))
		self.graph = QCheckBox('Graph lines behind the number')
		self.graph.toggled.connect(lambda on: self.root.setProperty('graph', on))
		column.addWidget(self.graph)

		column.addSpacing(10)
		row(button('Reset', self.reset), button('Copy for Claude', self.copy), button('Save PNG', self.save))
		column.addStretch(1)

		scroll = QScrollArea()
		scroll.setWidget(panel)
		scroll.setWidgetResizable(True)
		scroll.setFrameShape(QFrame.Shape.NoFrame)
		scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
		scroll.setMinimumWidth(420)
		self.panel = scroll

		self.container = QWidget.createWindowContainer(self.view, self)
		self.container.setMinimumSize(480, 340)
		split = QSplitter()
		split.addWidget(self.container)
		split.addWidget(scroll)
		split.setStretchFactor(0, 1)
		split.setCollapsible(0, False)
		split.setCollapsible(1, False)
		split.setSizes([1060, 440])
		self.line = QLabel()
		self.line.setSizePolicy(self.line.sizePolicy().Policy.Ignored, self.line.sizePolicy().Policy.Fixed)
		self.line.setContentsMargins(8, 2, 8, 4)
		layout = QVBoxLayout(self)
		layout.setContentsMargins(0, 0, 0, 0)
		layout.setSpacing(0)
		layout.addWidget(split, 1)
		layout.addWidget(self.line)

	# -- what the controls do

	def setMode(self, mode: str):
		self.mode = mode
		self.radios[mode].setChecked(True)
		for name, box in self.boxes.items():
			box.setVisible(name == mode)
		if mode == 'stone' and self.root.property('ground') == 'night':
			self.setGround('grid')
		self.fill()
		if mode in self.current:  # it has a picture already; otherwise the other number stays until it has one
			self.root.setProperty('mode', mode)
		self.want()

	# -- the stone tab --

	def updateStoneState(self):
		if not hasattr(self, 'tempSlider'):
			return
		state = list(stateAt((self.stoneTemp - 32) / 1.8).values())
		if self.stonePin:
			state[CHANNELS.index(self.stonePin)] = self.pinValue
		self.root.setProperty('stoneState', state)
		text = '  '.join(f'{name} {value:.2f}' for name, value in zip(CHANNELS, state))
		self.channelLabel.setText(f'{self.stoneTemp:.1f} °F\n{text}')

	def setTemp(self, value: float):
		self.stoneTemp = float(value)
		self.updateStoneState()

	def setPin(self, channel):
		self.stonePin = channel or None
		self.updateStoneState()

	def setPinValue(self, value: float):
		self.pinValue = float(value)
		self.updateStoneState()

	def toggleSweep(self):
		if self.sweeping:
			self.stopSweep()
		else:
			self.sweeping = True
			self.sweepT0 = time.perf_counter()
			self.sweepButton.setText('Stop sweep')
			self.sweepTimer.start()

	def stopSweep(self):
		self.sweeping = False
		self.sweepTimer.stop()
		if hasattr(self, 'sweepButton'):
			self.sweepButton.setText('Sweep 98 → 10 → 98 (24 s)')

	def sweepStep(self):
		t = time.perf_counter() - self.sweepT0
		if t >= 24.0:
			self.stopSweep()
			value = 98.0
		elif t <= 12.0:
			value = 98.0 - 88.0 * (t / 12.0)
		else:
			value = 10.0 + 88.0 * ((t - 12.0) / 12.0)
		self.stoneTemp = round(value, 2)
		self.tempSlider.set(self.stoneTemp)
		self.updateStoneState()

	def fill(self):
		"""Puts this mode's text and font in the controls."""
		mode = self.mode
		self.field.blockSignals(True)
		self.field.setText(self.text[mode])
		self.field.blockSignals(False)
		self.fontBox.blockSignals(True)
		self.fontBox.setCurrentIndex(self.fontBox.findData(self.fontPath[mode]))
		self.fontBox.blockSignals(False)
		for axis, slider in self.axisSliders.items():
			slider.default = float(AXES[mode][axis])
			slider.set(self.axes[mode][axis])
		self.axisSliders['ROND'].setEnabled(self.fontPath[mode] == ALLO)

	def setText_(self, text: str):
		self.text[self.mode] = text
		self.want()

	def setFont_(self, index: int):
		self.fontPath[self.mode] = self.fontBox.itemData(index)
		self.axisSliders['ROND'].setEnabled(self.fontPath[self.mode] == ALLO)
		self.want()

	def setAxis(self, axis: str, value: float):
		self.axes[self.mode][axis] = round(value)
		self.want()

	def breakAnew(self, own=False):
		self.seed = None if own else random.randrange(1, 100000)
		self.want()

	def followNumber(self):
		"""Puts the ice sliders where `weather()` wants them for the number in the box, read as °F."""
		try:
			celsius = (float(self.text['ice'].replace('°', '')) - 32) / 1.8
		except ValueError:
			self.line.setText('Type a number first')
			return
		baked, live = weather(celsius)
		for name, value in baked.items():
			self.bakedSliders[name].set(value)
		for name, value in live.items():
			self.live['ice'][name].set(value)
			self.apply('ice', name)
		self.want()

	def apply(self, mode: str, name: str):
		"""Sets one live property; nothing is baked."""
		item, controls = self.items[mode], self.live[mode]
		if name.startswith('deep.'):
			x, y = (controls[f'deep.{a}'].value if f'deep.{a}' in controls else 0.0 for a in 'xy')
			item.setProperty('deep', QVector2D(x, y))
		else:
			item.setProperty(name, controls[name].value)

	def togglePlay(self):
		playing = not self.root.property('playing')
		self.root.setProperty('playing', playing)
		self.playButton.setText('Pause' if playing else 'Play')

	def setGround(self, name: str, ask=False):
		if name == 'picture' and self.root.property('picture').isEmpty():
			if ask:
				self.choosePicture()
			name = 'picture' if not self.root.property('picture').isEmpty() else self.root.property('ground')
		self.root.setProperty('ground', name)
		self.groundBox.setCurrentIndex(self.groundBox.findData(name))

	def setPicture(self, path: str) -> bool:
		if QImage(path).isNull():
			return False
		self.root.setProperty('picture', QUrl.fromLocalFile(str(Path(path).resolve())))
		self.setGround('picture')
		return True

	def choosePicture(self):
		path, _ = QFileDialog.getOpenFileName(self, 'Picture for the ground', '', 'Pictures (*.png *.jpg *.jpeg *.webp *.bmp *.tif *.tiff *.heic)')
		if path and not self.setPicture(path):
			self.line.setText(f'Could not read {path}')

	def reset(self):
		self.text, self.fontPath = dict(TEXT), {m: ALLO for m in MODES}
		self.axes = {m: {k: AXES[m][k] for k in ('wght', 'ROND')} for m in MODES}
		self.seed = None
		self.stopSweep()
		self.stoneTemp, self.stonePin, self.pinValue = 62.0, None, 0.5
		self.tempSlider.set(self.stoneTemp)
		self.pinBox.setCurrentIndex(0)
		self.pinSlider.set(0.5)
		self.updateStoneState()
		for name, slider in self.bakedSliders.items():
			slider.set(slider.default)
		for mode in MODES:
			for name, control in self.live[mode].items():
				control.set(control.default)
				self.apply(mode, name)
		self.items['lava'].setProperty('clock', 0.0)
		if not self.root.property('playing'):
			self.togglePlay()
		self.colour.set(self.plainDefault)
		self.root.setProperty('plain', self.plainDefault)
		self.root.setProperty('picture', QUrl())
		self.setGround('grid' if self.mode == 'stone' else 'night')
		self.graph.setChecked(False)
		self.fill()
		self.want()

	def settings(self) -> str:
		"""Only what differs from the defaults, as short YAML-like text."""
		lines = [f'playground settings, made with {version()}', f'mode: {self.mode}']
		for mode in MODES:
			own = []
			if self.text[mode] != TEXT[mode]:
				own.append(f"  text: '{self.text[mode]}'")
			if self.fontPath[mode] != ALLO:
				path = Path(self.fontPath[mode])
				own.append(f'  font: {path.relative_to(HERE) if path.is_file() else self.fontPath[mode]}')
			own += [f'  {axis}: {value}' for axis, value in self.axes[mode].items() if value != AXES[mode][axis] and (axis != 'ROND' or self.fontPath[mode] == ALLO)]
			if mode == 'stone':
				if self.stoneTemp != 62 or self.stonePin:
					own.append(f'  temperature: {self.stoneTemp:g}')
				if self.stonePin:
					own += [f'  pin: {self.stonePin}', f'  pin-value: {self.pinValue:g}']
			if mode == 'ice':
				baked = [f'    {name}: {plain(s.value)}' for name, s in self.bakedSliders.items() if abs(s.value - s.default) > 1e-9]
				if self.seed is not None:
					baked.append(f'    seed: {self.seed}')
				if baked:
					own += ['  bake:'] + baked
			live, deep = [], False
			for name, control in self.live[mode].items():
				if control.value == control.default:
					continue
				if name.startswith('deep.'):
					deep = True
				else:
					live.append(f'    {name}: {plain(control.value)}')
			if deep:
				live.append(f"    deep: {plain([self.live[mode][f'deep.{a}'].value if f'deep.{a}' in self.live[mode] else 0.0 for a in 'xy'])}")
			if live:
				own += ['  live:'] + live
			if own:
				lines += [f'{mode}:'] + own
		ground = self.root.property('ground')
		if ground != 'night':
			extra = {'colour': lambda: f" {plain(self.colour.value)}", 'picture': lambda: f" {self.root.property('picture').toLocalFile()}"}.get(ground, lambda: '')
			lines.append(f'ground: {ground}{extra()}')
		if self.graph.isChecked():
			lines.append('graph lines: true')
		return '\n'.join(lines) + '\n'

	def copy(self):
		QApplication.clipboard().setText(self.settings())
		self.line.setText('Copied. Paste it in the chat')

	def picture(self) -> QImage:
		"""The preview at full resolution and full colour."""
		return self.view.grabWindow().convertToFormat(QImage.Format.Format_RGB888)

	def save(self, path: str = ''):
		if not path:
			name = f"{self.mode}-{self.text[self.mode].replace('°', '') or 'number'}.png"
			path, _ = QFileDialog.getSaveFileName(self, 'Save the preview', name, 'PNG (*.png)')
		if not path:
			return
		done = self.picture().save(path, 'PNG')
		self.line.setText(f'Saved {path}' if done else f'Could not save {path}')

	def shot(self, path: str) -> bool:
		"""The whole window. The widget grab leaves the Quick window blank, so that one is grabbed and painted in."""
		window = self.grab()
		painter = QPainter(window)
		painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
		painter.drawImage(QRect(self.container.mapTo(self, QPoint(0, 0)), self.container.size()), self.view.grabWindow())
		painter.end()
		return window.save(path, 'PNG')

	# -- baking

	def job(self) -> dict:
		mode = self.mode
		job = {'mode': mode, 'text': self.text[mode], 'font': self.fontPath[mode], 'axes': (('wght', self.axes[mode]['wght']), ('ROND', self.axes[mode]['ROND']), ('opsz', 14))}
		if mode == 'ice':
			job['freeze'] = {**{name: s.value for name, s in self.bakedSliders.items()}, 'seed': self.seed}
		return job

	def want(self):
		"""Notes what the current mode should show and bakes it after a short quiet, if that is something new."""
		if not hasattr(self, 'line'):
			return
		job = self.job()
		if job['text'] and self.wanted.get(job['mode']) != job:
			self.wanted[job['mode']] = job
			self.debounce.start()
		self.status()

	def submit(self):
		for mode, job in self.wanted.items():
			if self.asked.get(mode) != job:
				self.asked[mode] = job
				self.submitted += 1
				self.baker.ask(job)
		self.status()

	def arrived(self, result: dict):
		mode = result['mode']
		keys = self.wanted[mode].keys()
		if {k: result[k] for k in keys} != self.wanted[mode]:
			if 'folder' in result:
				shutil.rmtree(result['folder'], ignore_errors=True)
			if self.asked.get(mode) == {k: result[k] for k in keys}:  # asked again before the quiet was over
				del self.asked[mode]
				self.debounce.start()
			return
		if 'error' in result:
			self.problem[mode] = result['error']
			self.errors.append(result['error'])
			self.asked.pop(mode, None)
		else:
			self.problem.pop(mode, None)
			if mode == 'lava':
				none = [-9, 0]
				one, two = (list(result['hang']) + [none, none])[:2]
				self.items['lava'].setProperty('hang', QVector4D(*one, *two))
			self.root.setProperty(f'{mode}Baked', QUrl.fromLocalFile(str(result['folder'])).toString())
			self.root.setProperty(f'{mode}Ready', True)
			if mode in self.current:  # the new pictures are loaded by now: a file:// image loads at once
				shutil.rmtree(self.current[mode], ignore_errors=True)
			self.current[mode] = result['folder']
			self.timing[mode] = f"baked in {result['total']} ms (" + ', '.join(f'{k} {v}' for k, v in result['times'].items()) + ')'
			if result['wide']:
				self.timing[mode] += ' | too wide for the baked box, the ends are cut off'
		if mode == self.mode and mode in self.current:
			self.root.setProperty('mode', mode)
		self.view.update()
		self.status()

	# -- status

	def frame(self):
		self.stamps.append(time.perf_counter())

	def status(self):
		if not hasattr(self, 'line'):
			return
		now = time.perf_counter()
		self.stamps = [t for t in self.stamps if now - t <= 2.0]
		if self.mode == 'ice':
			rate = 'drawn only when something changes'       # so a frame rate would say nothing
		elif len(self.stamps) > 2:
			rate = f'{(len(self.stamps) - 1) / max(self.stamps[-1] - self.stamps[0], 1e-6):.0f} fps'
		else:
			rate = 'still (nothing moving)'
		mode = self.mode
		if self.debounce.isActive() or not self.baker.idle():
			state = 'baking...'
		elif mode in self.problem:
			state = f'bake failed: {self.problem[mode]}'
		elif not self.text[mode]:
			state = 'type a number'
		else:
			state = self.timing.get(mode, '')
		self.line.setText(f'{rate}  |  {state}')
		self.line.setToolTip(self.line.text())

	def settle(self, seconds=60.0, extra=0.15):
		"""Runs the event loop until every bake asked for is on screen."""
		end = time.perf_counter() + seconds
		quiet = None
		while time.perf_counter() < end:
			QApplication.processEvents()
			if not self.debounce.isActive() and self.baker.idle():
				quiet = quiet or time.perf_counter()
				if time.perf_counter() - quiet > extra:
					return True
			else:
				quiet = None
			time.sleep(0.005)
		return False

	def closeEvent(self, event):
		self.baker.stop()
		super().closeEvent(event)


def selftest(window: Playground) -> tuple[list, int]:
	"""Drives every control once. Returns what went wrong and how many things were driven."""
	failed, driven = [], 0

	def check(good, what):
		if not good:
			failed.append(what)

	def settled(what):
		nonlocal driven
		driven += 1
		check(window.settle(), f'{what}: bake did not settle')
		QApplication.processEvents()

	def shown():
		"""The preview differs from its bare ground, so a number is there."""
		mode = window.root.property('mode')
		full = window.picture()
		window.root.setProperty(f'{mode}Ready', False)
		bare = window.picture()
		window.root.setProperty(f'{mode}Ready', True)
		xs, ys = range(0, full.width(), 6), range(0, full.height(), 6)
		return sum(full.pixel(x, y) != bare.pixel(x, y) for x in xs for y in ys) / (len(xs) * len(ys)) > 0.03

	settled('start')
	for mode in ('lava', 'stone', 'ice'):
		window.radios[mode].click()
		settled(f'{mode} switch')
		check(window.root.property('mode') == mode and shown(), f'{mode}: preview is blank')
		window.field.setText('-8°' if mode == 'ice' else '105°')
		settled(f'{mode} text')
		families = [i for i, (label, path) in enumerate(window.fonts) if i and not Path(path).is_file()]
		for index in [i for i, (_, path) in enumerate(window.fonts) if i and Path(path).is_file()] + families[:1] + [0]:
			window.fontBox.setCurrentIndex(index)
			settled(f'{mode} font {window.fonts[index][0]}')
		for axis, slider in window.axisSliders.items():
			slider.slider.setValue((slider.slider.minimum() + slider.slider.maximum()) // 2)
			settled(f'{mode} {axis}')
		check(shown(), f'{mode}: preview is blank after the font controls')
		if mode == 'stone':
			window.tempSlider.slider.setValue(round((28.0 - window.tempSlider.low) / (window.tempSlider.high - window.tempSlider.low) * window.tempSlider.STEPS))
			QApplication.processEvents()
			check(window.root.property('stoneState')[8] > 0.1 and '28.0 °F' in window.channelLabel.text(), 'the temperature slider did not move the state')
			window.pinBox.setCurrentIndex(window.pinBox.findData('beads'))
			window.pinSlider.slider.setValue(window.pinSlider.STEPS)
			QApplication.processEvents()
			check(window.root.property('stoneState')[4] == 1.0, 'pinning a channel did not pin it')
			window.pinBox.setCurrentIndex(0)
			window.pinSlider.set(0.5)
			drawn = window.items['stone'].property('clock')
			window.settle(extra=0.4)
			check(window.items['stone'].property('clock') > drawn, 'the stone clock does not run')
			window.tempSlider.set(62.0)
			driven += 3
		if mode == 'ice':
			for name, slider in window.bakedSliders.items():
				for position in (slider.slider.maximum(), 0, int(slider.slider.maximum() * 0.4)):
					slider.slider.setValue(position)
					driven += 1
				settled(f'ice bake {name}')
			window.breakButton.click()
			check(window.seed is not None, 'break it differently did not set a seed')
			settled('break')
			window.ownButton.click()
			check(window.seed is None, "the number's own did not clear the seed")
			settled('own')
			window.field.setText('32°')
			window.weatherButton.click()
			settled('set for the temperature')
			check(abs(window.items['ice'].property('wet') - weather(0)[1]['wet']) < 1e-5 and window.bakedSliders['thaw'].value > 0.5, 'set for the temperature did not move the sliders')
			window.reset()
			settled('reset after the temperature')
		before = window.submitted
		for name, control in window.live[mode].items():
			if isinstance(control, Swatch):
				control.pick(QColor('#ff8844'))
			else:
				for position in (0, control.slider.maximum(), control.slider.maximum() // 3):
					control.slider.setValue(position)
					QApplication.processEvents()
					driven += 1
			value = window.items[mode].property(name.split('.')[0])
			if name.startswith('deep.'):
				value = getattr(value, name[-1])()
			check(value == control.value if isinstance(control, Swatch) else abs(value - control.value) < 1e-5, f'{mode} live {name} did not reach the item')
		check(window.settle() and window.submitted == before, f'{mode}: a live control rebaked')
		if mode == 'lava':
			start = window.items['lava'].property('clock')
			window.settle(extra=1.0)
			check(window.items['lava'].property('clock') > start, 'the lava clock does not run')
			window.playButton.click()
			window.settle(extra=0.2)
			start = window.items['lava'].property('clock')
			window.settle(extra=0.5)
			check(window.items['lava'].property('clock') == start, 'pause does not stop the clock')
			window.playButton.click()
			driven += 2

	picture = window.folder / 'ground.png'
	image = QImage(64, 48, QImage.Format.Format_RGB888)
	image.fill(QColor('#2f8f5f'))
	image.save(str(picture))
	window.colour.pick(QColor('#804020'))
	check(window.root.property('ground') == 'colour', 'the colour ground was not chosen')
	check(window.setPicture(str(picture)), 'the picture was not read')
	for index, name in enumerate(GROUNDS):
		window.groundBox.setCurrentIndex(index)
		window.groundBox.activated.emit(index)
		settled(f'ground {name}')
		check(window.root.property('ground') == name and shown(), f'ground {name}: not shown')
	window.graph.setChecked(True)
	settled('graph lines')
	window.copy()
	text = QApplication.clipboard().text()
	check(all(word in text for word in ('made with', 'mode: ice', 'live:', 'graph lines: true')), f'copied settings look wrong: {text!r}')
	saved = window.folder / 'saved.png'
	window.save(str(saved))
	back = QImage(str(saved))
	check(not back.isNull() and back.width() == round(window.view.width() * window.view.devicePixelRatio()) and back.depth() >= 24, 'Save PNG did not write a full picture')
	check(window.shot(str(window.folder / 'window.png')), 'the window shot was not written')
	window.reset()
	settled('reset')
	check(window.settings().splitlines()[1:] == ['mode: ice'], f'after reset something still differs: {window.settings()!r}')
	driven += 3
	check(not window.view.errors(), 'view.errors() is not empty')
	check(not window.warnings, f'QML warnings: {window.warnings[:5]}')
	check(not window.errors, f'errors: {window.errors[:5]}')
	left = sorted(p.name for p in window.folder.iterdir() if p.is_dir())
	check(len(left) <= 4, f'old bakes were not deleted: {left}')
	return failed, driven


def _no_activate():
	"""Stay out of the Dock/frontmost list: capture windows must never take the keyboard from whoever is typing."""
	try:
		import ctypes, ctypes.util
		objc = ctypes.CDLL(ctypes.util.find_library('objc'))
		objc.objc_getClass.restype = ctypes.c_void_p
		objc.objc_getClass.argtypes = [ctypes.c_char_p]
		objc.sel_registerName.restype = ctypes.c_void_p
		objc.sel_registerName.argtypes = [ctypes.c_char_p]
		msg0 = ctypes.CFUNCTYPE(ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p)(('objc_msgSend', objc))
		nsapp = msg0(objc.objc_getClass(b'NSApplication'), objc.sel_registerName(b'sharedApplication'))
		msg1 = ctypes.CFUNCTYPE(None, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_long)(('objc_msgSend', objc))
		msg1(nsapp, objc.sel_registerName(b'setActivationPolicy:'), 1)
	except Exception:
		pass


def main() -> int:
	parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
	parser.add_argument('--shot', metavar='OUT.png', help='save a picture of the whole window once the number is baked, then quit')
	parser.add_argument('--selftest', action='store_true', help='drive every control once and quit')
	parser.add_argument('--mode', choices=MODES, default='ice')
	parser.add_argument('--text')
	parser.add_argument('--ground', help=f"{', '.join(k for k in GROUNDS if k != 'picture')}, #rrggbb or a picture's path")
	parser.add_argument('--font', help='Allo, a name from ./fonts, a font file or an installed family')
	argv = sys.argv[1:]
	if '--text' in argv[:-1]:  # so that `--text -8°` is not taken for an option
		at = argv.index('--text')
		argv[at:at + 2] = [f'--text={argv[at + 1]}']
	args = parser.parse_args(argv)

	# Qt writes to stderr from the render thread, so no Python message handler: the self-test reads stderr from a file instead.
	log = screen = None
	if args.selftest:
		log = tempfile.TemporaryFile('w+')
		screen = os.dup(2)
		os.dup2(log.fileno(), 2)

	app = QApplication(sys.argv[:1])
	_no_activate()
	folder = Path(tempfile.mkdtemp(prefix='ice-lava-'))
	atexit.register(shutil.rmtree, folder, ignore_errors=True)
	raised = []
	sys.excepthook = lambda kind, value, trace: (raised.append(f'{kind.__name__}: {value}'), traceback.print_exception(kind, value, trace))
	window = Playground(folder)
	try:
		window.resize(1500, 900)
		if args.text is not None:
			window.text[args.mode] = args.text[:4]
		if args.font:
			named = {label.split(' (')[0].lower(): path for label, path in window.fonts}
			font = named.get(args.font.lower())
			if font is None and Path(args.font).is_file():
				font = str(Path(args.font).resolve())
				bake._fontId(font)
				window.fontBox.addItem(Path(font).name, font)
			if font is None:
				parser.error(f'no font called {args.font!r}')
			window.fontPath[args.mode] = font
		if args.ground:
			if args.ground in GROUNDS and args.ground != 'picture':
				window.setGround(args.ground)
			elif args.ground.startswith('#') and QColor(args.ground).isValid():
				window.colour.pick(QColor(args.ground))
			elif not window.setPicture(args.ground):
				parser.error(f'no ground or readable picture called {args.ground!r}')
		window.setMode(args.mode)
		if args.selftest or args.shot:                  # non-interactive: grab without taking the keyboard from whoever is typing
			window.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
			window.setWindowFlags(window.windowFlags() | Qt.WindowType.Tool | Qt.WindowType.WindowDoesNotAcceptFocus)
		window.show()

		if args.selftest:
			failed, driven = selftest(window)
			failed += raised
			os.dup2(screen, 2)
			log.seek(0)
			noisy = [line.rstrip() for line in log if any(w in line.lower() for w in ('qml', 'shader', 'qquick', 'qrhi', 'traceback', 'error', 'failed', 'qthread', 'qobject'))]
			failed += noisy[:10]
			for line in failed:
				print(line, file=sys.stderr)
			print(f"selftest {'FAILED' if failed else 'OK'}: {driven} actions, {window.submitted} bakes, {len(window.warnings)} QML warnings, {len(noisy)} error lines, {len(failed)} failures")
			return 1 if failed else 0

		if args.shot:
			good = window.settle() and window.mode in window.current
			window.settle(extra=1.5)
			good = window.shot(args.shot) and good and not window.warnings
			for line in window.warnings + window.errors + raised:
				print(line, file=sys.stderr)
			print(window.line.text())
			return 0 if good else 1

		# Let Ctrl-C quit through the event loop, so the temporary folder is removed.
		signal.signal(signal.SIGINT, lambda *_: app.quit())
		signal.signal(signal.SIGTERM, lambda *_: app.quit())
		return app.exec()
	finally:
		window.baker.stop()
		window.close()


if __name__ == '__main__':
	raise SystemExit(main())
