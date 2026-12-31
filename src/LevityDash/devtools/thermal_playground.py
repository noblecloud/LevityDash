#!/usr/bin/env python
"""Dev-only desktop playground for the temperature reactivity of the ice / stone / lava number.

One temperature control (-10..110 °F) drives the same path a `lava-ice: {stone: true}` label takes on the Quick
board: `lib/ui/lava_ice.py` picks the look (lava at 86 °F and up, stone between, ice at 14 °F and down),
`lib/ui/thermal_state.py` gives the twelve stone channels, `bakery.py` bakes the pictures of the reading in its own
process, and the real `devtools/glass_quick/ThermalValue.qml` shows them: the numeral follows the temperature
(98° at 98 ... 12° at 12), the state glides, a changed stone number crumbles into the next, both stone and lava are
cross-dissolved in the last 4 °F before lava, and nothing moves while nothing changes.

    python src/LevityDash/devtools/thermal_playground.py
    python src/LevityDash/devtools/thermal_playground.py --shot out.png [--temp 84] [--ground night]
    python src/LevityDash/devtools/thermal_playground.py --selftest
    python src/LevityDash/devtools/thermal_playground.py --list

`--shot` and `--selftest` are non-focusing and never open a visible window (NSApp activation policy Accessory,
Tool / WindowDoesNotAcceptFocus, WA_DontShowOnScreen); a plain launch shows the window. It does not import the
app's package (importing LevityDash starts it), so it needs only PySide6, numpy and scipy, and writes only to a
cache folder under the system temp dir (`LEVITY_THERMAL_CACHE` overrides it), which `Bakery` trims itself.
"""
from __future__ import annotations

import argparse
import atexit
import importlib.util
import json
import math
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import traceback
import types
from pathlib import Path

sys.dont_write_bytecode = True
os.environ.setdefault('QML_DISABLE_DISK_CACHE', '1')
os.environ.setdefault('QSG_RHI_DISABLE_SHADER_DISK_CACHE', '1')

DEVTOOLS = Path(__file__).resolve().parent
HERE = DEVTOOLS / 'lava_quick'
if str(HERE) not in sys.path:
	sys.path.insert(0, str(HERE))

from PySide6.QtCore import QPoint, QRect, QRegularExpression, Qt, QTimer, QUrl
from PySide6.QtGui import QColor, QImage, QPainter, QRegularExpressionValidator
from PySide6.QtQuick import QQuickItem, QQuickView
from PySide6.QtWidgets import (
	QApplication, QComboBox, QDoubleSpinBox, QFrame, QGridLayout, QHBoxLayout, QLabel, QLineEdit, QPushButton,
	QScrollArea, QSlider, QSplitter, QVBoxLayout, QWidget,
)

from bakery import Bakery, job as bakeJob


def _ui():
	"""`lava_ice` and `thermal_state`: the real modules, loaded by path when the app package is not loaded.
	Importing `LevityDash` starts the app (config, backend client), which a standalone playground must not do."""
	if 'LevityDash.lib.ui.lava_ice' in sys.modules or 'LevityDash' in sys.modules:
		from LevityDash.lib.ui import lava_ice, thermal_state
		return lava_ice, thermal_state
	ui = DEVTOOLS.parent / 'lib' / 'ui'
	own = {}

	def load(name, path):
		spec = importlib.util.spec_from_file_location(name, path)
		module = importlib.util.module_from_spec(spec)
		own[name] = module
		sys.modules[name] = module
		spec.loader.exec_module(module)
		return module

	for package in ('LevityDash', 'LevityDash.lib', 'LevityDash.lib.ui'):
		own[package] = types.ModuleType(package)
		own[package].__path__ = [str(ui)]
		sys.modules[package] = own[package]
	try:
		thermal_state = load('LevityDash.lib.ui.thermal_state', ui / 'thermal_state.py')
		load('LevityDash.lib.ui.thermal', ui / 'thermal.py')
		lava_ice = load('LevityDash.lib.ui.lava_ice', ui / 'lava_ice.py')
	finally:
		for name, module in own.items():
			if sys.modules.get(name) is module:
				del sys.modules[name]
	return lava_ice, thermal_state


lava_ice, thermal_state = _ui()

#: The label's spec: `lava-ice: {stone: true}` with the default anchors — lava ≥ 86 °F, ice ≤ 14 °F.
SPEC = lava_ice.LavaIce(stone=True)
LAVA_F = SPEC.lavaFrom * 1.8 + 32.0          # 86 °F
ICE_F = thermal_state.iceEnd(SPEC.span)      # 14 °F
HOT_MARGIN = 4.0                             # last °F before lava where both stone and lava are drawn
LANTERN = 0.55                               # quickthermal: light ice gives itself with a dark sky behind
LOW, HIGH = -10.0, 110.0
DEFAULT_TEMP = 62.0
DEFAULT_GROUND = 'grid'
SCENARIOS = (98, 90, 84, 62, 46, 28, 14, 8, -5)
GROUNDS = {'grid': 'Black grid, white lines', 'night': 'Night sky', 'day': 'Day sky', 'card': 'Card'}
CHANNELS = ('molten', 'crust', 'matte', 'damp', 'beads', 'drip', 'rime', 'crackWiden', 'skin', 'core', 'clarity', 'thaw')
SWEEP = (98.0, 10.0, 24.0)                   # start, low, seconds
#: What is behind the number for `inner` (quickthermal `_inner` reads the sky's lightness): a representative colour.
GROUND_SKY = {'grid': '#000000', 'night': '#222840', 'day': '#bfe0f8', 'card': '#23262d'}


def version() -> str:
	"""The commit these files come from, so that settings can be read against the right defaults."""
	try:
		return subprocess.run(['git', '-C', str(DEVTOOLS), 'rev-parse', '--short', 'HEAD'], capture_output=True, text=True, timeout=5, check=True).stdout.strip()
	except (OSError, subprocess.SubprocessError):
		return 'an unknown version'


def numberAt(fahrenheit: float) -> int:
	"""The whole-degree reading a temperature is shown as: the board only draws whole degrees this way."""
	return int(math.floor(float(fahrenheit) + 0.5))


def textAt(fahrenheit: float) -> str:
	"""The numeral's text at this temperature: 98° at 98, 12° at 12."""
	return f'{numberAt(fahrenheit)}°'


def readingFor(fahrenheit: float):
	"""`lava_ice.read` for the label at this temperature, or None (never, across -10..110 with stone)."""
	temp = min(HIGH, max(LOW, float(fahrenheit)))
	return lava_ice.read(textAt(temp), (temp - 32.0) / 1.8, SPEC)


def lookFor(fahrenheit: float) -> str:
	reading = readingFor(fahrenheit)
	return reading.look if reading is not None else 'none'


def stateForReading(reading) -> tuple:
	"""The twelve stone channels the board passes for this reading: of its rounded number, as `about.json` has it."""
	celsius = reading.number if reading.unit == 'c' else (reading.number - 32.0) / 1.8
	return thermal_state.stateAt(celsius, SPEC.span).values()


def hotBlend(fahrenheit: float) -> float:
	"""How much lava shows through a stone number at this temperature (quickthermal `_row`): 0 .. 1 over the last 4 °F."""
	t = max(0.0, min(1.0, (fahrenheit - (LAVA_F - HOT_MARGIN)) / HOT_MARGIN))
	return t * t * (3.0 - 2.0 * t)


def innerForGround(ground: str) -> float:
	"""quickthermal `_inner`: the darker the sky behind the ice, the more light the ice gives itself."""
	bright = QColor(GROUND_SKY.get(ground, '#000000')).lightnessF()
	return round(LANTERN * max(0.0, min(1.0, (0.40 - bright) / 0.32)), 2)


def settingsText(temperature: float, ground: str) -> str:
	"""The text Copy settings puts on the clipboard; `parseSettings` reads it back."""
	return '\n'.join([f'thermal playground settings, made with {version()}', f'temperature: {round(float(temperature), 2):g}', f'ground: {ground}']) + '\n'


def parseSettings(text: str) -> dict:
	"""Temperature and ground from the text `settingsText` writes; anything else is ignored. Raises ValueError on a bad value."""
	found = {}
	for raw in (text or '').splitlines():
		line = raw.strip()
		if not line or ':' not in line:
			continue
		key, value = (part.strip() for part in line.split(':', 1))
		if key == 'temperature':
			try:
				temperature = float(value.rstrip('°fF '))
			except ValueError:
				raise ValueError(f'temperature is not a number: {value!r}') from None
			if not LOW <= temperature <= HIGH:
				raise ValueError(f'temperature must be {LOW:g}..{HIGH:g} °F, not {value!r}')
			found['temperature'] = temperature
		elif key == 'ground':
			if value not in GROUNDS:
				raise ValueError(f'ground is one of {", ".join(GROUNDS)}, not {value!r}')
			found['ground'] = value
	return found


def cacheFolder() -> Path:
	return Path(os.environ.get('LEVITY_THERMAL_CACHE') or (Path(tempfile.gettempdir()) / 'levity-thermal-playground'))


def padHang(hang) -> list:
	"""Bakery's drip hang as two [x, y] pairs, padded like quickthermal's row."""
	pairs = [[float(v) for v in pair] for pair in (hang or [])[:2]]
	while len(pairs) < 2:
		pairs.append([-9.0, 0.0])
	return pairs


def flatHang(hang) -> list:
	return [v for pair in padHang(hang) for v in pair]


class Playground(QWidget):
	SLOT = 'value'

	def __init__(self, folder: Path, scratch: Path):
		super().__init__()
		self.setWindowTitle('Thermal playground — ice / stone / lava')
		self.folder, self.scratch = Path(folder), Path(scratch)
		self.folder.mkdir(parents=True, exist_ok=True)
		self.warnings, self.errors, self.problem = [], [], None
		self.temp = DEFAULT_TEMP
		self.ground = DEFAULT_GROUND
		self.reading, self.look = None, 'stone'
		self.asked = None
		self.baked, self.bakedLava = {}, {}
		self._lastLook, self._lastState, self._from = None, None, None
		self._changed, self._sent = 0.0, {}
		self.clock, self.sweeping, self.sweepT0 = 0.0, False, 0.0

		self.view = QQuickView()
		self.view.setResizeMode(QQuickView.ResizeMode.SizeRootObjectToView)
		self.view.engine().warnings.connect(lambda found: self.warnings.extend(w.toString() for w in found))
		self.view.setSource(QUrl.fromLocalFile(str(HERE / 'thermal_playground.qml')))
		if self.view.status() != QQuickView.Status.Ready:
			raise SystemExit('QML errors:\n' + '\n'.join(e.toString() for e in self.view.errors()))
		self.root = self.view.rootObject()
		self.root.setProperty('ground', self.ground)
		self.root.setProperty('inner', innerForGround(self.ground))
		self.numberItem = self.root.findChild(QQuickItem, 'number')

		self.bakery = Bakery(self.folder, self)
		self.bakery.ready.connect(self.arrived)
		self.bakery.failed.connect(self.failed)

		self.build()
		self.sweepTimer = QTimer(self, interval=33)
		self.sweepTimer.timeout.connect(self.sweepStep)
		self.clockTimer = QTimer(self, interval=33)
		self.clockTimer.timeout.connect(self.tick)
		self.ticker = QTimer(self, interval=200)
		self.ticker.timeout.connect(self.status)
		self.ticker.start()
		self.setTemperature(DEFAULT_TEMP, force=True)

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

		heading('Temperature')
		self.tempLabel = QLabel(textAt(DEFAULT_TEMP))
		self.tempLabel.setAlignment(Qt.AlignmentFlag.AlignCenter)
		self.tempLabel.setStyleSheet('font-size: 28px; font-weight: 600;')
		column.addWidget(self.tempLabel)
		self.slider = QSlider(Qt.Orientation.Horizontal)
		self.slider.setRange(int(LOW * 10), int(HIGH * 10))
		self.slider.valueChanged.connect(lambda tenths: self.setTemperature(tenths / 10.0, slider=True))
		column.addWidget(self.slider)
		self.spin = QDoubleSpinBox()
		self.spin.setRange(LOW, HIGH)
		self.spin.setDecimals(1)
		self.spin.setSingleStep(1.0)
		self.spin.setSuffix(' °F')
		self.spin.valueChanged.connect(lambda value: self.setTemperature(value, spin=True))
		self.degreeField = QLineEdit()
		self.degreeField.setPlaceholderText('62°')
		self.degreeField.setFixedWidth(86)
		self.degreeField.setValidator(QRegularExpressionValidator(QRegularExpression('[0-9.\\-°fF ]{0,10}')))
		self.degreeField.returnPressed.connect(self.typed)
		self.degreeField.editingFinished.connect(self.typed)
		row(self.spin, QLabel('typed °F:'), self.degreeField, QLabel('e.g. 62°, -5'))

		heading('Sweep')
		self.sweepButton = button(f'Play sweep {SWEEP[0]:g} → {SWEEP[1]:g} → {SWEEP[0]:g} ({SWEEP[2]:g} s)', self.toggleSweep)
		column.addWidget(self.sweepButton)

		heading('Scenarios')
		grid = QGridLayout()
		grid.setContentsMargins(0, 0, 0, 0)
		self.scenarioButtons = {}
		for index, degrees in enumerate(SCENARIOS):
			made = button(f'{degrees:g}°', lambda degrees=degrees: self.setTemperature(degrees))
			made.setToolTip(f'{degrees:g} °F — {lookFor(degrees)}')
			grid.addWidget(made, index // 3, index % 3)
			self.scenarioButtons[degrees] = made
		column.addLayout(grid)

		heading('Ground')
		self.groundBox = QComboBox()
		for key, label in GROUNDS.items():
			self.groundBox.addItem(label, key)
		self.groundBox.setCurrentIndex(self.groundBox.findData(self.ground))
		self.groundBox.activated.connect(lambda index: self.setGround(self.groundBox.itemData(index)))
		column.addWidget(self.groundBox)

		heading('Readout')
		self.lookLabel = QLabel()
		self.lookLabel.setWordWrap(True)
		column.addWidget(self.lookLabel)
		self.boundsLabel = QLabel(f'lava ≥ {LAVA_F:g} °F   ·   stone between   ·   ice ≤ {ICE_F:.1f} °F (table end, ~14 °F)')
		self.boundsLabel.setWordWrap(True)
		column.addWidget(self.boundsLabel)
		self.bakeLabel = QLabel()
		self.bakeLabel.setWordWrap(True)
		column.addWidget(self.bakeLabel)
		self.fpsLabel = QLabel()
		column.addWidget(self.fpsLabel)
		self.stateLabel = QLabel()
		self.stateLabel.setWordWrap(True)
		self.stateLabel.setStyleSheet('font-family: monospace; font-size: 11px;')
		column.addWidget(self.stateLabel)

		self.messageLabel = QLabel()
		self.messageLabel.setWordWrap(True)
		column.addWidget(self.messageLabel)

		column.addSpacing(10)
		row(button('Reset', self.reset), button('Copy settings', self.copy))
		column.addStretch(1)

		scroll = QScrollArea()
		scroll.setWidget(panel)
		scroll.setWidgetResizable(True)
		scroll.setFrameShape(QFrame.Shape.NoFrame)
		scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
		scroll.setMinimumWidth(440)
		self.panel = scroll

		self.container = QWidget.createWindowContainer(self.view, self)
		self.container.setMinimumSize(480, 340)
		split = QSplitter()
		split.addWidget(self.container)
		split.addWidget(scroll)
		split.setStretchFactor(0, 1)
		split.setCollapsible(0, False)
		split.setCollapsible(1, False)
		split.setSizes([1020, 470])
		self.line = QLabel()
		self.line.setContentsMargins(8, 2, 8, 4)
		layout = QVBoxLayout(self)
		layout.setContentsMargins(0, 0, 0, 0)
		layout.setSpacing(0)
		layout.addWidget(split, 1)
		layout.addWidget(self.line)

	# -- temperature and the live material path

	def setTemperature(self, value: float, force: bool = False, slider=False, spin=False):
		value = min(HIGH, max(LOW, round(float(value), 2)))
		self.temp = value
		self.syncControls(slider=slider, spin=spin)
		reading = readingFor(value)
		if reading is not None and (force or reading != self.asked):
			self.ask(reading)
		self.updateReadout()

	def syncControls(self, slider=False, spin=False):
		if not slider:
			self.slider.blockSignals(True)
			self.slider.setValue(int(round(self.temp * 10)))
			self.slider.blockSignals(False)
		if not spin:
			self.spin.blockSignals(True)
			self.spin.setValue(self.temp)
			self.spin.blockSignals(False)
		self.degreeField.blockSignals(True)
		self.degreeField.setText(f'{round(self.temp, 2):g}°')
		self.degreeField.blockSignals(False)
		if hasattr(self, 'tempLabel'):
			self.tempLabel.setText(textAt(self.temp))

	def typed(self):
		text = self.degreeField.text().strip()
		match = re.match(r'^\s*(-?\d+(?:\.\d+)?)\s*°?\s*[fF]?\s*$', text)
		if match is None:
			self.message('Type a temperature in °F, like 62° or -5°'); self.syncControls(); return
		value = float(match.group(1))
		if not LOW <= value <= HIGH:
			self.message(f'Temperature must be {LOW:g}..{HIGH:g} °F'); self.syncControls(); return
		self.setTemperature(value)
		self.message(f'{textAt(self.temp)} ({self.look})')

	def ask(self, reading):
		"""A new reading: the same hand-over quickthermal asks its Bakery for, with the state glide's starting point."""
		previous = self._lastLook
		if self._lastState is not None:
			self._from = self._lastState
		elif previous == 'lava':
			self._from = list(thermal_state.stateAt(SPEC.lavaFrom, SPEC.span).values())
		elif previous == 'ice':
			self._from = list(thermal_state.stateAt((ICE_F - 32.0) / 1.8, SPEC.span).values())
		else:
			self._from = None
		self.asked, self.reading, self.look = reading, reading, reading.look
		label_celsius = reading.number if reading.unit == 'c' else (reading.number - 32.0) / 1.8
		self._lastLook = reading.look
		self._lastState = list(thermal_state.stateAt(label_celsius, SPEC.span).values())
		self._changed = time.monotonic()
		self.problem = None
		self.bakery.want(self.SLOT, reading.number, reading.unit, reading.look, sign=reading.sign)
		if reading.look == 'stone' and self.wantsLava():
			self.bakery.want(self.SLOT + '#lava', reading.number, reading.unit, 'lava', sign=reading.sign)
		else:
			self.bakery.forget(self.SLOT + '#lava')
			self.bakedLava.pop(self.SLOT, None)
		self.sendPreview()
		self.kickClock()

	def wantsLava(self) -> bool:
		reading = self.asked
		if reading is None or reading.look != 'stone':
			return False
		celsius = reading.number if reading.unit == 'c' else (reading.number - 32.0) / 1.8
		return celsius * 1.8 + 32.0 > LAVA_F - HOT_MARGIN

	def arrived(self, slot: str, made: dict):
		if slot == self.SLOT + '#lava':
			if self.wantsLava():
				self.bakedLava[self.SLOT] = made
				self.sendPreview()
				self.kickClock()
			return
		if slot != self.SLOT or self.asked is None:
			return
		wanted = self.bakery.wanted.get(self.SLOT)
		if wanted and Path(made.get('folder', '')).name != wanted:
			return
		self.baked[self.SLOT] = made
		self.sendPreview()
		self.kickClock()

	def failed(self, slot: str, reason: str):
		self.problem = f'{slot}: {reason}'
		self.errors.append(self.problem)
		self.updateReadout()

	def _send(self, name: str, value):
		previous = self._sent.get(name, _MISSING)
		if previous is not _MISSING and previous == value:
			return
		self._sent[name] = list(value) if isinstance(value, list) else value
		self.root.setProperty(name, value)

	def sendPreview(self):
		"""Hands ThermalValue the same row quickthermal `_row` builds, from what Bakery has made so far."""
		made = self.baked.get(self.SLOT)
		if made is None:
			return
		self._send('made', {'look': made['look'], 'folder': made['folder'], 'props': made.get('props') or {}, 'hang': flatHang(made.get('hang'))})
		if made['look'] == 'stone':
			celsius = made.get('celsius', 0.0)
			state = list(thermal_state.stateAt(celsius, SPEC.span).values())
			hot = hotBlend(celsius * 1.8 + 32.0)
			lava = self.bakedLava.get(self.SLOT) if hot > 0.01 else None
			self._send('rowState', state)
			self._send('rowFrom', self._from)
			self._send('rowHot', hot)
			self._send('rowLava', {'folder': lava['folder'], 'hang': padHang(lava.get('hang')), 'props': lava.get('props') or {}} if lava else None)
			self._send('rowSeed', int(made.get('seed', 1)))
		else:
			self._send('rowState', None)
			self._send('rowFrom', None)
			self._send('rowHot', 0.0)
			self._send('rowLava', None)

	# -- frame clock: like glass_quick/layer.qml's thermal timer

	def frameRate(self):
		"""The stones' / lava's frame cap at this moment, straight from quickthermal `_row`."""
		made = self.baked.get(self.SLOT)
		if made is None:
			return 0, 'waiting for the first bake'
		if made['look'] == 'lava':
			live = bool(self.numberItem is not None and self.numberItem.property('lively'))
			return (30, 'a drop falls') if live else (20, 'boil')
		if made['look'] == 'ice':
			return 0, 'ice keeps its picture'
		celsius = made.get('celsius', 0.0)
		state = list(thermal_state.stateAt(celsius, SPEC.span).values())
		if time.monotonic() - self._changed < 2.6:
			return 30, 'settling'
		if state[0] > 0.05:
			return 20, 'seams glow'
		if state[5] > 0.05:
			return 15, 'a runner'
		if state[6] > 0.05:
			return 10, 'sparkle'
		return 0, 'nothing moving'

	def kickClock(self):
		fps, _ = self.frameRate()
		if fps <= 0:
			self.clockTimer.stop()
			return
		interval = max(10, int(round(1000.0 / fps)))
		if not self.clockTimer.isActive():
			self.clockTimer.setInterval(interval)
			self.clockTimer.start()
		elif self.clockTimer.interval() != interval:
			self.clockTimer.setInterval(interval)

	def tick(self):
		fps, _ = self.frameRate()
		if fps <= 0:
			self.clockTimer.stop()
			self.status()
			return
		interval = max(10, int(round(1000.0 / fps)))
		if self.clockTimer.interval() != interval:
			self.clockTimer.setInterval(interval)
		self.clock += interval / 1000.0
		self.root.setProperty('clock', self.clock)
		self.status()

	# -- the controls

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
		self.sweepButton.setText(f'Play sweep {SWEEP[0]:g} → {SWEEP[1]:g} → {SWEEP[0]:g} ({SWEEP[2]:g} s)')

	def sweepStep(self):
		t = time.perf_counter() - self.sweepT0
		half = SWEEP[2] / 2.0
		if t >= SWEEP[2]:
			self.stopSweep()
			self.setTemperature(SWEEP[0])
			return
		if t <= half:
			value = SWEEP[0] - (SWEEP[0] - SWEEP[1]) * (t / half)
		else:
			value = SWEEP[1] + (SWEEP[0] - SWEEP[1]) * ((t - half) / half)
		self.setTemperature(round(value, 2))

	def setGround(self, name: str):
		if name not in GROUNDS:
			return
		self.ground = name
		self.root.setProperty('ground', name)
		self.root.setProperty('inner', innerForGround(name))
		if hasattr(self, 'groundBox'):
			self.groundBox.blockSignals(True)
			self.groundBox.setCurrentIndex(self.groundBox.findData(name))
			self.groundBox.blockSignals(False)
		self.updateReadout()

	def reset(self):
		self.stopSweep()
		self.setGround(DEFAULT_GROUND)
		self.setTemperature(DEFAULT_TEMP, force=True)
		self.message('Reset')

	def message(self, text: str):
		if hasattr(self, 'messageLabel'):
			self.messageLabel.setText(text)

	def settings(self) -> str:
		return settingsText(self.temp, self.ground)

	def loadSettings(self, text: str) -> bool:
		try:
			found = parseSettings(text)
		except ValueError as error:
			self.message(str(error))
			return False
		if 'ground' in found:
			self.setGround(found['ground'])
		if 'temperature' in found:
			self.setTemperature(found['temperature'])
		self.message('Loaded settings')
		return True

	def copy(self):
		QApplication.clipboard().setText(self.settings())
		self.message('Copied. Paste it in the chat')

	# -- readout

	def updateReadout(self):
		if not hasattr(self, 'lookLabel'):
			return
		reading = self.reading
		look = reading.look if reading is not None else '—'
		self.lookLabel.setText(f'active look: {look}   ({textAt(self.temp)} at {self.temp:.1f} °F)')
		if reading is not None:
			state = list(stateForReading(reading))
			rows = []
			for start in range(0, len(CHANNELS), 4):
				rows.append('  '.join(f'{name:<11}{value:4.2f}' for name, value in zip(CHANNELS[start:start + 4], state[start:start + 4])))
			self.stateLabel.setText(f'{textAt(self.temp)} stone channels\n' + '\n'.join(rows))
		else:
			self.stateLabel.setText('')
		self.status()

	def bakeState(self) -> tuple:
		"""('ready' | 'baking…' | 'failed…', how many pieces of the current reading Bakery still owes)."""
		if self.problem:
			return f'failed: {self.problem}', 0
		reading = self.reading
		if reading is None:
			return 'waiting', 0
		keys = [(bakeJob(reading.number, reading.unit, reading.look, sign=reading.sign)['key'], self.baked.get(self.SLOT))]
		if reading.look == 'stone' and self.wantsLava():
			keys.append((bakeJob(reading.number, reading.unit, 'lava', sign=reading.sign)['key'], self.bakedLava.get(self.SLOT)))
		waiting = [key for key, made in keys if not (made and Path(made.get('folder', '')).name == key)]
		if not waiting:
			return 'ready', 0
		working = sum(1 for key in waiting if key in self.bakery.asked)
		return f'baking… ({len(waiting)} for this reading, {working} in the bakery process)', len(waiting)

	def status(self):
		if not hasattr(self, 'line'):
			return
		fps, why = self.frameRate()
		bake, _ = self.bakeState()
		rate = f'{fps} fps ({why})' if fps else f'still ({why})'
		self.fpsLabel.setText(f'fps cap: {rate}')
		self.bakeLabel.setText(f'bake: {bake}')
		self.line.setText(f'{rate}  |  bake: {bake}  |  {len(self.warnings)} QML warnings')

	# -- capture

	def picture(self) -> QImage:
		"""The preview at full resolution and full colour."""
		return self.view.grabWindow().convertToFormat(QImage.Format.Format_RGB888)

	def shot(self, path: str) -> bool:
		"""The whole window. The widget grab leaves the Quick window blank, so that one is grabbed and painted in."""
		window = self.grab()
		painter = QPainter(window)
		painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
		painter.drawImage(QRect(self.container.mapTo(self, QPoint(0, 0)), self.container.size()), self.view.grabWindow())
		painter.end()
		return window.save(path, 'PNG')

	def previewShown(self) -> bool:
		"""Something other than the bare ground is drawn: hide the number and compare."""
		item = self.numberItem
		if item is None or item.property('front') < 0:
			return False
		full = self.picture()
		item.setVisible(False)
		QApplication.processEvents()
		bare = self.picture()
		item.setVisible(True)
		QApplication.processEvents()
		xs, ys = range(0, full.width(), 6), range(0, full.height(), 6)
		return sum(full.pixel(x, y) != bare.pixel(x, y) for x in xs for y in ys) / (len(xs) * len(ys)) > 0.02

	def settle(self, seconds: float = 60.0, extra: float = 0.15) -> bool:
		"""Runs the event loop until the current reading (and its lava hand-over, near the lava end) is on screen."""
		end = time.perf_counter() + seconds
		quiet = None
		while time.perf_counter() < end:
			QApplication.processEvents()
			_, waiting = self.bakeState()
			present = self.numberItem is not None and self.numberItem.property('front') >= 0
			if waiting == 0 and present:
				quiet = quiet or time.perf_counter()
				if time.perf_counter() - quiet > extra:
					return True
			else:
				quiet = None
			time.sleep(0.005)
		return False

	def closeEvent(self, event):
		self.clockTimer.stop()
		self.sweepTimer.stop()
		self.ticker.stop()
		process = self.bakery.process
		if process is not None:   # a queued readyRead must not reach the bakery after it has let the process go
			try:
				process.readyReadStandardOutput.disconnect(self.bakery._read)
			except (RuntimeError, TypeError):
				pass
		self.bakery.stop()
		super().closeEvent(event)


_MISSING = object()


def selftest(window: Playground) -> tuple[list, int]:
	failed, driven = [], 0

	def check(good, what):
		if not good:
			failed.append(what)

	def settled(what, extra=0.3):
		nonlocal driven
		driven += 1
		check(window.settle(extra=extra), f'{what}: bake did not settle')
		QApplication.processEvents()

	settled('start')
	check(window.look == 'rock', f'start look is {window.look}, expected rock')
	check(window.previewShown(), 'start: preview is blank')

	# The real table's ice end for the default span is 13.7 °F (the 14 °F anchor mapped through 1..30 °C): 14.0 is
	# still stone (its core at 1%), 13.5 is ice. Lava switches at 86 °F.
	for temp, look in ((98.0, 'lava'), (86.0, 'lava'), (85.9, 'rock'), (84.0, 'rock'), (62.0, 'rock'), (46.0, 'rock'), (44.0, 'rock'), (43.0, 'stone'), (26.0, 'stone'), (14.0, 'stone'), (13.5, 'ice'), (8.0, 'ice'), (-5.0, 'ice')):
		window.slider.setValue(int(round(temp * 10)))     # drive the slider itself, as a person would
		QApplication.processEvents()
		settled(f'{temp:g} °F')
		check(abs(window.temp - temp) < 1e-6, f'{temp:g} °F: the slider set {window.temp:g} °F')
		check(window.look == look, f'{temp:g} °F: look {window.look}, expected {look}')
		check(window.previewShown(), f'{temp:g} °F ({look}): preview is blank')
		made = window.baked.get(window.SLOT)
		about = Path(made['folder']) / 'about.json' if made else None
		text = json.loads(about.read_text())['text'] if about and about.is_file() else None
		check(text == textAt(temp), f'{temp:g} °F: numeral text is {text!r}, expected {textAt(temp)!r}')
		check(textAt(temp) in window.lookLabel.text(), f'{temp:g} °F: readout does not show {textAt(temp)}')
		if temp == 84.0:
			check(window.root.property('rowLava') is not None, '84 °F: the lava hand-over was not requested')
			check(abs(window.root.property('rowHot') - hotBlend(84.0)) < 1e-3, f'84 °F: rowHot is {window.root.property("rowHot")}')
		if temp in (26.0, 62.0, 84.0):
			state = list(stateForReading(window.reading))
			check(len(state) == 12 and any(v > 0 for v in state), f'{temp:g} °F: the stone state is empty')
			check(all(name in window.stateLabel.text() for name in CHANNELS), f'{temp:g} °F: the readout misses channels')
			check(window.stateLabel.text().strip() != '', f'{temp:g} °F: the 12-channel readout is empty')

	window.setTemperature(98.0)
	settled('sweep start')
	window.sweepButton.click()
	QApplication.processEvents()
	check(window.sweeping, 'the sweep did not start')
	start = window.temp
	until = time.perf_counter() + 1.0
	while time.perf_counter() < until:
		QApplication.processEvents()
		time.sleep(0.01)
	check(abs(window.temp - start) > 0.5, f'the sweep did not move the temperature (still {window.temp:g})')
	window.sweepButton.click()
	QApplication.processEvents()
	check(not window.sweeping, 'the sweep did not stop')
	driven += 2

	for ground in GROUNDS:
		window.setGround(ground)
		settled(f'ground {ground}')
		check(window.root.property('ground') == ground, f'ground {ground}: not set')
		check(window.previewShown(), f'ground {ground}: preview is blank')
	window.setGround(DEFAULT_GROUND)
	driven += 1

	window.setTemperature(84.0)
	settled('copy temperature')
	window.copy()
	text = QApplication.clipboard().text()
	check(f'temperature: 84' in text and f'ground: {DEFAULT_GROUND}' in text, f'copied settings look wrong: {text!r}')
	window.setTemperature(62.0)
	settled('before load')
	check(window.loadSettings(text), 'the copied settings did not load')
	settled('after load')
	check(abs(window.temp - 84.0) < 1e-6 and window.ground == DEFAULT_GROUND, f'settings round trip landed on {window.temp:g} °F, {window.ground}')
	window.reset()
	settled('reset')
	check(window.settings().splitlines()[1:] == settingsText(DEFAULT_TEMP, DEFAULT_GROUND).splitlines()[1:], f'after reset something still differs: {window.settings()!r}')
	driven += 4

	saved = window.scratch / 'window.png'
	check(window.shot(str(saved)), 'the window shot was not written')
	check(not QImage(str(saved)).isNull(), 'the window shot is empty')
	check(not window.view.errors(), 'view.errors() is not empty')
	check(not window.warnings, f'QML warnings: {window.warnings[:5]}')
	check(not window.errors, f'errors: {window.errors[:5]}')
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


def listing() -> str:
	return '\n'.join([
		'scenarios: ' + ', '.join(f'{t:g}°F ({lookFor(t)})' for t in SCENARIOS),
		'grounds: ' + ', '.join(GROUNDS),
		f'looks: lava ≥ {LAVA_F:g} °F, stone between, ice ≤ {ICE_F:.1f} °F (the table end, ~14 °F); dual bake from {LAVA_F - HOT_MARGIN:g} °F',
		'channels: ' + ' '.join(CHANNELS),
	])


def main() -> int:
	parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
	parser.add_argument('--shot', metavar='OUT.png', help='save a picture of the whole window at the starting temperature, then quit')
	parser.add_argument('--selftest', action='store_true', help='drive the slider across the range and quit')
	parser.add_argument('--list', action='store_true', help='print the scenarios, grounds, look boundaries and channels, then quit')
	parser.add_argument('--temp', type=float, help=f'the starting or shot temperature, {LOW:g}..{HIGH:g} °F')
	parser.add_argument('--ground', choices=tuple(GROUNDS), help='the background ground')
	args = parser.parse_args()

	if args.list:
		print(listing())
		return 0

	headless = bool(args.selftest or args.shot)
	log = screen = None
	if args.selftest:
		log = tempfile.TemporaryFile('w+')
		screen = os.dup(2)
		os.dup2(log.fileno(), 2)

	app = QApplication(sys.argv[:1])
	if headless:
		_no_activate()
	folder = cacheFolder()
	scratch = Path(tempfile.mkdtemp(prefix='thermal-playground-'))
	atexit.register(shutil.rmtree, scratch, ignore_errors=True)
	raised = []
	sys.excepthook = lambda kind, value, trace: (raised.append(f'{kind.__name__}: {value}'), traceback.print_exception(kind, value, trace))
	window = Playground(folder, scratch)
	try:
		window.resize(1500, 900)
		if args.temp is not None:
			window.setTemperature(args.temp)
		if args.ground:
			window.setGround(args.ground)
		if headless:   # never open a visible window or take the keyboard from whoever is typing
			window.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
			window.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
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
			print(f"selftest {'FAILED' if failed else 'OK'}: {driven} actions, {len(window.warnings)} QML warnings, {len(noisy)} error lines, {len(failed)} failures")
			return 1 if failed else 0

		if args.shot:
			good = window.settle(extra=1.2) and window.numberItem is not None and window.numberItem.property('front') >= 0
			good = window.shot(args.shot) and good and not window.warnings
			for line in window.warnings + window.errors + raised:
				print(line, file=sys.stderr)
			print(window.line.text())
			return 0 if good else 1

		signal.signal(signal.SIGINT, lambda *_: app.quit())
		signal.signal(signal.SIGTERM, lambda *_: app.quit())
		return app.exec()
	finally:
		window.close()


if __name__ == '__main__':
	raise SystemExit(main())
