#!/usr/bin/env python
"""Dev-only: the thermal goo lab - slide a temperature through the goo clock and tweak every temperature-reactive knob.

The thermal goo (`lib/ui/thermal.py`, opt-in `thermal: {temperature: 31, ...}` on a `goo` text effect) turns the goo to
lava when it is hot and to ice when it is cold, and leaves it alone across your comfort band. This window draws the real
goo clock on its own stage and edits it through the label's own properties, so what you see is what a dashboard gets.

    poetry run python src/LevityDash/devtools/thermal_lab.py

Left: the live clock on a ground, the temperature (a big slider from -30 to 50 C, a number entry, a C/F switch and a Play
button that sweeps it), and a row of small previews at -20, -5, 5, 15, 22, 30, 38 and 45 C so the whole range is in view at
once (click one to jump there). Right: one tab per group of ``ThermalSpec`` (Mapping, Gradient, Lava, Frost, Motion,
Liquid), built from the dataclass fields' metadata (`dataclasses.fields`): a slider for a number, a colour picker for a
colour, a stop editor for a colour gradient (add and remove stops; ``keep ink`` makes a stop the label's own colour), a
checkbox where a number may be left out (the comfort band). Each tab has *Reset group*. The ``Goo`` tab is the base look
the thermal one starts from (Neal's live clock: Allo Variable wght 900 ROND 100, depth .015, spread .015, rim .11, dome .155,
orbit .45 at radius .9, morph change animation).

- Presets: Default, Magma, Frozen lake, Dry ice, Subtle.
- Copy YAML / Save YAML write the label with its ``text-effect`` (only what differs from the defaults); Save PNG writes the
  stage at 2x in full colour; Filmstrip PNG writes the thermometer sweep, -30 to 50 C, as a grid of frames.
- The status line shows the render time and which path made the goo: GPU (googpu.py, a comfortable temperature) or CPU (a
  thermal look is drawn by `thermal_overlay.py`, numpy, not on the GPU yet).

Not a `pyproject` entry point on purpose, like the Studio: an entry point imports `LevityDash` first, which builds the
config object at import time. `_studio_env.prepare()` (below, only when run as a program) points every LevityDash
directory at a throwaway temp dir before that import, so the lab never reads or writes the real config.

Qt rules this window obeys (learned in the Studio, see CLAUDE.md): never delete or rebuild a scene item or a control
inside its own event (the preview is rebuilt on a 0 ms timer, the stop editor rebuilds its rows on one, and Python
references are kept), and debounce slider drags (60 ms; while a slider is held the goo is drawn once, still and at
half detail, and the animated full-quality picture follows 400 ms after release, since a flowing crust is eight frames).
"""
import argparse
import dataclasses
import math
import os
import signal
import sys
import time
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
if __name__ == '__main__':
	# Before the first LevityDash import: keep the lab off the real config (see _studio_env.py).
	import _studio_env
	_studio_env.prepare()
sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

import yaml
from PySide6.QtCore import QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QImage, QLinearGradient, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
	QApplication, QCheckBox, QColorDialog, QDoubleSpinBox, QFileDialog, QFrame, QGraphicsRectItem, QGraphicsView, QHBoxLayout,
	QLabel, QLineEdit, QMenu, QPushButton, QRadioButton, QScrollArea, QSlider, QSplitter, QTabWidget, QToolButton, QVBoxLayout, QWidget,
)

from LevityDash.devtools._studio_stage import StudioScene, StudioStage, DATA_PRESETS
from LevityDash.lib import light as lightlib
from LevityDash.lib.ui import text_effect, thermal
from LevityDash.lib.ui.colors import backdrop as backdroplib
from LevityDash.lib.ui.colors.color import Color
from LevityDash.lib.ui.font_axes import FontAxes
from LevityDash.lib.ui.frontends.PySide import texteffect as fx
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.Label import Label
from LevityDash.lib.ui.thermal import ThermalSpec
from LevityDash.lib.ui.value_change import ChangeSpec

#: The preview's real size in pixels (Save PNG writes it at twice this).
STAGE = (760, 360)
#: The little previews' size in pixels, and where they sit on the thermometer (°C).
THUMB = (300, 150)
THUMB_TEMPS = (-20, -5, 5, 15, 22, 30, 38, 45)
#: The slider's range in °C.
T_MIN, T_MAX = -30.0, 50.0
#: How long input must be quiet before the goo is rebuilt; after a slider is let go, with the animation.
SETTLE_MS, ANIMATED_SETTLE_MS = 60, 400

GROUNDS = {
	'dusk':  {'gradient': {0.0: '#2b3a55', 1.0: '#5b6f8f'}, 'angle': 170},
	'light': {'gradient': {0.0: '#dbe1ea', 1.0: '#a9b6c9'}, 'angle': 170},
	'dark':  {'gradient': {0.0: '#0c1018', 1.0: '#232b3a'}, 'angle': 170},
}

#: Neal's live clock: the goo `thermal` is laid over.
BASE = {'text': '10:42', 'font': 'Allo Variable', 'wght': 900, 'rond': 100, 'color': '#fbf7ec', 'tracking': -0.03,
        'depth': 0.015, 'spread': 0.015, 'rim': 0.11, 'dome': 0.155, 'orbit': 0.45, 'orbitRadius': 0.9, 'change': 'morph', 'ground': 'dusk'}

#: Looks to start from: the fields of `ThermalSpec` they change (by their dataclass names).
PRESETS = {
	'Default': {},
	'Magma': {
		'lavaAbove': 12.0, 'crustCoverage': 0.78, 'crustScale': 0.27, 'crustContrast': 0.95, 'crustCracks': 1.0,
		'crustColour': '#120505', 'crackColour': '#ffa13a', 'glowRadius': 0.34, 'glowStrength': 1.1, 'emberBloom': 1.1,
		'ink': ((-1.0, '#bfe3ff'), (-0.5, '#e6f4ff'), (0.0, None), (0.5, '#c4501c'), (1.0, '#2a0905')),
		'core': ((-1.0, '#5aa8ec'), (-0.4, '#a6d6f7'), (0.0, None), (0.3, '#e8380a'), (0.7, '#ff5a0e'), (1.0, '#ff8a1c')),
		'wobbleHot': 0.018, 'wobbleSpeedHot': 0.14, 'viscosityHot': 0.5,
	},
	'Frozen lake': {
		'frostBelow': 16.0, 'frostCoverage': 1.0, 'frostWhiteness': 0.95, 'frostTint': '#bfe0ff', 'rimeWidth': 0.07,
		'crystalCount': 60, 'crystalLength': 0.1, 'crystalBranching': 0.4, 'coreAmountCold': 0.85, 'coreDepthCold': 0.14,
		'ink': ((-1.0, '#eef8ff'), (-0.5, '#f4faff'), (0.0, None), (0.5, '#ffcb87'), (1.0, '#4a1308')),
		'core': ((-1.0, '#2f86d8'), (-0.4, '#8cc8f4'), (0.0, None), (0.3, '#ff6a14'), (0.7, '#ff7a14'), (1.0, '#ff9a22')),
		'glossCold': 0.9, 'rimCold': 0.9, 'spreadCold': 0.6,
	},
	'Dry ice': {
		'frostBelow': 24.0, 'frostCoverage': 1.0, 'frostWhiteness': 1.0, 'frostTint': '#f2f8ff', 'rimeWidth': 0.12,
		'rimeScale': 0.05, 'frostThickness': 0.034, 'crystalCount': 30, 'crystalLength': 0.09, 'crystalBranching': 0.9,
		'crystalSparkle': 1.0, 'coreAmountCold': 0.25, 'coreDepthCold': 0.2,
		'ink': ((-1.0, '#ffffff'), (-0.5, '#f4f9ff'), (0.0, None), (0.5, '#ffcb87'), (1.0, '#4a1308')),
		'core': ((-1.0, '#cfe6ff'), (-0.4, '#e0efff'), (0.0, None), (0.3, '#ff6a14'), (0.7, '#ff7a14'), (1.0, '#ff9a22')),
		'rimCold': 0.3, 'glossCold': 0.25, 'domeCold': 0.9, 'spreadCold': 0.8,
	},
	'Subtle': {
		'lavaAbove': 22.0, 'frostBelow': 28.0, 'crustCoverage': 0.3, 'crustContrast': 0.5, 'crustCracks': 0.35, 'glowStrength': 0.35,
		'glowRadius': 0.12, 'emberBloom': 0.3, 'frostCoverage': 0.45, 'frostWhiteness': 0.6, 'crystalCount': 14, 'crystalLength': 0.05,
		'ink': ((-1.0, '#e3f1ff'), (0.0, None), (1.0, '#f6c08e')), 'core': ((-1.0, '#a9d3f3'), (0.0, None), (1.0, '#ff9a4a')),
		'coreAmountHot': 0.5, 'coreAmountCold': 0.3, 'spreadHot': 1.25, 'spreadCold': 0.8, 'domeHot': 1.1, 'domeCold': 0.8,
		'rimCold': 0.3, 'glossCold': 0.2, 'wobbleHot': 0.006,
	},
}


def toF(c: float) -> float:
	return c * 9.0 / 5.0 + 32.0


def toC(f: float) -> float:
	return (f - 32.0) * 5.0 / 9.0


def hexOf(color: QColor) -> str:
	return f'#{color.red():02x}{color.green():02x}{color.blue():02x}'


def _decimals(step) -> int:
	if not step:
		return 2
	return max(0, min(4, -int(math.floor(math.log10(step) + 1e-9))))


def _fix(value):
	"""A spec value as plain YAML: tuples as lists, stops as a heat-to-colour mapping."""
	return value


# Section: controls built from the dataclass metadata

class NumberRow(QWidget):
	"""A slider with its value, for a `float` or `int` field; with `optional` a checkbox that leaves it out (None)."""
	changed = Signal(object)

	def __init__(self, meta: dict, value, integer: bool = False, optional: bool = False):
		super().__init__()
		self.lo, self.hi, self.step = float(meta['min']), float(meta['max']), float(meta['step'] or 0.01)
		self.integer, self.optional = integer, optional
		self.steps = max(1, int(round((self.hi - self.lo) / self.step)))
		self.digits = 0 if integer else _decimals(self.step)
		row = QHBoxLayout(self)
		row.setContentsMargins(0, 0, 0, 0)
		self.check = QCheckBox() if optional else None
		if self.check is not None:
			row.addWidget(self.check)
			self.check.toggled.connect(self._edited)
		self.slider = QSlider(Qt.Orientation.Horizontal)
		self.slider.setRange(0, self.steps)
		self.slider.valueChanged.connect(self._edited)
		row.addWidget(self.slider, 1)
		self.readout = QLabel()
		self.readout.setMinimumWidth(52)
		self.readout.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
		row.addWidget(self.readout)
		self.set(value)

	def sliderValue(self) -> float:
		return self.lo + self.slider.value() * self.step

	def value(self):
		if self.optional and not self.check.isChecked():
			return None
		v = round(self.sliderValue(), self.digits + 2)
		return int(round(v)) if self.integer else v

	def set(self, value):
		for w in (self.slider, self.check):
			if w is not None:
				w.blockSignals(True)
		if self.check is not None:
			self.check.setChecked(value is not None)
		fallback = value if value is not None else (self.lo + self.hi) / 2
		self.slider.setValue(int(round((float(fallback) - self.lo) / self.step)))
		for w in (self.slider, self.check):
			if w is not None:
				w.blockSignals(False)
		self._readout()

	def _readout(self):
		off = self.optional and not self.check.isChecked()
		self.slider.setEnabled(not off)
		self.readout.setText('config' if off else f'{self.sliderValue():.{self.digits}f}')

	def _edited(self, *_):
		self._readout()
		self.changed.emit(self.value())


class ColourRow(QWidget):
	"""A swatch that opens the colour dialog, and the hex beside it."""
	changed = Signal(object)

	def __init__(self, value: str):
		super().__init__()
		row = QHBoxLayout(self)
		row.setContentsMargins(0, 0, 0, 0)
		self.swatch = QPushButton()
		self.swatch.setFixedSize(34, 22)
		self.swatch.clicked.connect(self._pick)
		self.edit = QLineEdit()
		self.edit.setMaximumWidth(90)
		self.edit.editingFinished.connect(self._typed)
		row.addWidget(self.swatch)
		row.addWidget(self.edit)
		row.addStretch(1)
		self.set(value)

	def value(self) -> str:
		return self.edit.text().strip().lower()

	def set(self, value: str):
		self._last = value
		self.edit.setText(value)
		self.swatch.setStyleSheet(f'background: {value}; border: 1px solid #555;')

	def _pick(self):
		chosen = QColorDialog.getColor(QColor(self.value()), self, 'Colour')
		if chosen.isValid():
			self.set(hexOf(chosen))
			self.changed.emit(self.value())

	def _typed(self):
		try:
			thermal.hexToRgb(self.edit.text())
		except ValueError:
			self.set(self._last)
			return
		self._last = self.edit.text().strip().lower()
		self.set(self._last)
		self.changed.emit(self.value())


class GradientBar(QWidget):
	"""The stops drawn as the gradient they make, mixed in Oklab, with a tick at each stop."""

	def __init__(self):
		super().__init__()
		self.stops, self.lo, self.hi, self.ink = (), -1.0, 1.0, '#fbf7ec'
		self.setMinimumHeight(26)

	def show_(self, stops, lo, hi, ink):
		self.stops, self.lo, self.hi, self.ink = stops, lo, hi, ink
		self.update()

	def paintEvent(self, _):
		p = QPainter(self)
		w, h = self.width(), self.height()
		if not self.stops:
			return
		xs = [self.lo + (self.hi - self.lo) * i / max(w - 1, 1) for i in range(w)]
		rgb = thermal.gradient(self.stops, xs, self.ink)
		for i in range(w):
			p.setPen(QColor.fromRgbF(*[float(c) for c in rgb[i]]))
			p.drawLine(i, 0, i, h - 6)
		p.setPen(QPen(QColor('#ffffff'), 1))
		for pos, _c in self.stops:
			x = int((pos - self.lo) / (self.hi - self.lo) * (w - 1))
			p.drawLine(x, h - 8, x, h - 1)


class StopsRow(QWidget):
	"""Colour stops over a range: add and remove, move, recolour; a stop can be the label's own ink (`None`)."""
	changed = Signal(object)

	def __init__(self, meta: dict, value):
		super().__init__()
		self.lo, self.hi = float(meta['min']), float(meta['max'])
		self.stops = [list(s) for s in value]
		self.ink = BASE['color']
		box = QVBoxLayout(self)
		box.setContentsMargins(0, 0, 0, 0)
		self.bar = GradientBar()
		box.addWidget(self.bar)
		self.rowsBox = QVBoxLayout()
		self.rowsBox.setSpacing(2)
		box.addLayout(self.rowsBox)
		add = QPushButton('Add stop')
		add.clicked.connect(self._add)
		box.addWidget(add, 0, Qt.AlignmentFlag.AlignLeft)
		self._rebuild()

	def value(self) -> tuple:
		return tuple(sorted(((round(p, 3), c) for p, c in self.stops), key=lambda s: s[0]))

	def set(self, value):
		self.stops = [list(s) for s in value]
		self._rebuild()

	def _emit(self):
		self.bar.show_(self.value(), self.lo, self.hi, self.ink)
		self.changed.emit(self.value())

	def _rebuild(self):
		while self.rowsBox.count():
			item = self.rowsBox.takeAt(0)
			if (w := item.widget()) is not None:
				w.setParent(None)
				w.deleteLater()
		for index, (pos, colour) in enumerate(sorted(self.stops, key=lambda s: s[0])):
			row = QWidget()
			lay = QHBoxLayout(row)
			lay.setContentsMargins(0, 0, 0, 0)
			spin = QDoubleSpinBox()
			spin.setRange(self.lo, self.hi)
			spin.setSingleStep(0.05)
			spin.setDecimals(2)
			spin.setValue(pos)
			keep = QCheckBox('keep ink')
			keep.setChecked(colour is None)
			picker = ColourRow(colour or self.ink)
			picker.setEnabled(colour is not None)
			remove = QPushButton('x')
			remove.setFixedWidth(26)
			remove.setEnabled(len(self.stops) > 1)
			spin.valueChanged.connect(lambda v, i=index: self._move(i, v))
			keep.toggled.connect(lambda on, i=index, pk=picker: self._keep(i, on, pk))
			picker.changed.connect(lambda c, i=index: self._recolour(i, c))
			remove.clicked.connect(lambda _=False, i=index: QTimer.singleShot(0, lambda: self._remove(i)))
			for w in (spin, keep, picker, remove):
				lay.addWidget(w)
			lay.addStretch(1)
			self.rowsBox.addWidget(row)
		self.bar.show_(self.value(), self.lo, self.hi, self.ink)

	def _sorted(self):
		return sorted(self.stops, key=lambda s: s[0])

	def _move(self, index, v):
		self._sorted()[index][0] = v
		self._emit()

	def _keep(self, index, on, picker):
		stop = self._sorted()[index]
		stop[1] = None if on else (picker.value() or '#ffffff')
		picker.setEnabled(not on)
		self._emit()

	def _recolour(self, index, colour):
		self._sorted()[index][1] = colour
		self._emit()

	def _remove(self, index):
		if len(self.stops) > 1:
			self.stops.remove(self._sorted()[index])
			self._rebuild()
			self._emit()

	def _add(self):
		ordered = self._sorted()
		gaps = [(b[0] - a[0], (a[0] + b[0]) / 2) for a, b in zip(ordered, ordered[1:])]
		pos = max(gaps)[1] if gaps else (self.lo + self.hi) / 2
		colour = thermal.rgbToHex(thermal.gradient(self.value(), pos, self.ink))
		self.stops.append([round(pos, 3), colour])
		self._rebuild()
		self._emit()


# Section: a stage (a real label on a ground) used for the big preview and for the little ones

class Stage:
	"""One label on its own scene: the real `Label`, set up as the text effect lab sets it up."""

	def __init__(self, size: tuple[int, int], view: QGraphicsView):
		self.size = size
		self.view = view   # the goo is made at this view's scale, so the stage on screen is the one it is sharp for
		self.scene = StudioScene(self.view)
		self.scene.setSceneRect(QRectF(0, 0, *size))
		self.view.setScene(self.scene)
		self.ground = QGraphicsRectItem(self.scene.sceneRect())
		self.ground.setPen(QPen(Qt.PenStyle.NoPen))
		self.ground.setZValue(-100)
		self.ground.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
		self.scene.addItem(self.ground)
		self.stage = StudioStage(self.scene, DATA_PRESETS['Generic 0-100'])
		self.stage.setRect(self.scene.sceneRect())
		self.stage.resizeHandles.setVisible(False)
		self.stage.resizeHandles.setEnabled(False)
		with self.stage.action_pool:
			self.label = Label(parent=self.stage, geometry={'x': 0, 'y': 0, 'width': 1, 'height': 1, 'fillParent': True},
			                   text=BASE['text'], font=BASE['font'], alignment='Center', color=BASE['color'], margins=('4%', '4%', '4%', '4%'))
		flags = self.label.GraphicsItemFlag
		for flag in (flags.ItemIsMovable, flags.ItemIsSelectable, flags.ItemIsFocusable):
			self.label.setFlag(flag, False)
		self.label.setAcceptHoverEvents(False)
		for handles in (self.label.resizeHandles, self.label.marginHandles):
			handles.setEnabled(False)
			handles.setVisible(False)
		self.label.textBox._effectAsync = False   # the thermal goo is made on the spot, so the picture is ready when we read it

	def setGround(self, name: str):
		self.ground.setBrush(backdroplib.decode(GROUNDS[name]).brush(self.scene.sceneRect()))

	def setFont(self, wght: int, rond: int, tracking: float):
		spec = {'wght': wght, 'ROND': rond}
		spec['fallback'] = dict(spec)
		self.label.fontAxes = FontAxes(spec)
		self.label.tracking = tracking

	def render(self, scale: float = 1.0) -> QImage:
		rect = self.scene.sceneRect()
		image = QImage(QSize(max(1, round(rect.width() * scale)), max(1, round(rect.height() * scale))), QImage.Format.Format_ARGB32)
		image.fill(QColor('#000000'))
		painter = QPainter(image)
		painter.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing | QPainter.RenderHint.SmoothPixmapTransform)
		self.scene.render(painter, QRectF(image.rect()), rect)
		painter.end()
		return image


class Preview(QGraphicsView):
	"""The big stage's view: fitted into the window."""

	def resizeEvent(self, event):
		super().resizeEvent(event)
		if self.scene() is not None:
			self.fitInView(self.scene().sceneRect(), Qt.AspectRatioMode.KeepAspectRatio)


class Thumb(QLabel):
	clicked = Signal(float)

	def __init__(self, temp: float):
		super().__init__()
		self.temp = temp
		self.setAlignment(Qt.AlignmentFlag.AlignCenter)
		self.setMinimumSize(110, 62)
		self.setCursor(Qt.CursorShape.PointingHandCursor)

	def mousePressEvent(self, event):
		self.clicked.emit(self.temp)


# Section: the lab

class ThermalLab(QWidget):
	"""The stage and the temperature on the left, every knob on the right."""

	def __init__(self, stage: tuple[int, int] = None, thumbs: bool = True):
		super().__init__()
		self.setWindowTitle('Thermal goo lab')
		self.resize(1380, 920)
		self.spec = ThermalSpec()
		self.temp = 31.0
		self.fahrenheit = False
		self.base = dict(BASE)
		self._closed = False
		self._dragging = 0
		self._lastMs = 0.0
		self._lastPath = ''
		self._thumbsOn = thumbs
		self._thumbQueue: list = []
		self._playDir = 1.0
		self._controls: dict[str, QWidget] = {}
		self._stageSize = stage or STAGE
		fx.ORBIT_START_AFTER = 0.0

		from LevityDash.lib.ui.frontends.PySide import googpu
		googpu.enable()   # a comfortable temperature is the plain goo: GPU where there is OpenGL 4.1 (LEVITY_GOO_GPU=0 keeps the CPU)
		lightlib.override(lightlib.Light(135.0, 35.0, 1.0, 'sun'))

		self.preview = Preview()
		self.main = Stage(self._stageSize, self.preview)
		self.main.label.textBox._effectAsync = True   # a still goo is made on a worker; the old picture stays until it lands
		self.preview.setFrameShape(QFrame.Shape.NoFrame)
		self.preview.setBackgroundBrush(QColor('#080a0e'))
		self.preview.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing | QPainter.RenderHint.SmoothPixmapTransform)
		self.preview.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
		self.preview.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
		self.preview.setMinimumSize(420, 220)
		self.small = Stage(THUMB, QGraphicsView())

		self.applyTimer = QTimer(self, singleShot=True, interval=SETTLE_MS, timeout=self._apply)
		self.thumbTimer = QTimer(self, singleShot=True, interval=500, timeout=self._startThumbs)
		self.playTimer = QTimer(self, interval=80, timeout=self._playStep)
		self.clockTimer = QTimer(self, interval=1000, timeout=self._tickClock)
		self.rebuildTimer = QTimer(self, singleShot=True, interval=0)

		self._build()
		self._applyBase()
		self._apply()
		self._scheduleThumbs()

	# -- chrome --

	def _build(self):
		outer = QHBoxLayout(self)
		outer.setContentsMargins(0, 0, 0, 0)
		split = QSplitter(Qt.Orientation.Horizontal)
		outer.addWidget(split)

		left = QWidget()
		lbox = QVBoxLayout(left)
		lbox.setContentsMargins(8, 8, 8, 8)
		lbox.addWidget(self.preview, 1)
		lbox.addLayout(self._temperatureBar())
		lbox.addWidget(self._thumbRow())
		self.status = QLabel('')
		self.status.setWordWrap(True)
		lbox.addWidget(self.status)
		split.addWidget(left)

		side = QWidget()
		side.setMinimumWidth(500)
		side.setMaximumWidth(680)
		sbox = QVBoxLayout(side)
		sbox.setContentsMargins(8, 8, 8, 8)
		sbox.addLayout(self._buttons())
		self.tabs = QTabWidget()
		self.tabs.setUsesScrollButtons(False)
		for group, specFields in thermal.groups().items():
			self.tabs.addTab(self._groupTab(group, specFields), group)
		self.tabs.addTab(self._gooTab(), 'Goo')
		sbox.addWidget(self.tabs, 1)
		split.addWidget(side)
		split.setStretchFactor(0, 1)
		split.setStretchFactor(1, 0)
		split.setSizes([900, 480])

	def _buttons(self) -> QHBoxLayout:
		bar = QHBoxLayout()
		presets = QToolButton()
		presets.setText('Presets')
		presets.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
		menu = QMenu(presets)
		for name in PRESETS:
			menu.addAction(name, lambda name=name: self.loadPreset(name))
		presets.setMenu(menu)
		bar.addWidget(presets)
		for text, slot in (('Copy YAML', self.copyYaml), ('Save YAML', self.saveYaml), ('Save PNG', self.savePng), ('Filmstrip', self.saveFilmstrip)):
			button = QPushButton(text)
			button.clicked.connect(slot)
			bar.addWidget(button)
		bar.addStretch(1)
		return bar

	def _temperatureBar(self) -> QHBoxLayout:
		box = QVBoxLayout()
		self.big = QLabel()
		font = self.big.font()
		font.setPointSize(22)
		font.setBold(True)
		self.big.setFont(font)
		box.addWidget(self.big)
		row = QHBoxLayout()
		self.tempSlider = QSlider(Qt.Orientation.Horizontal)
		self.tempSlider.setRange(int(T_MIN * 10), int(T_MAX * 10))
		self.tempSlider.setMinimumHeight(34)
		self.tempSlider.setValue(int(self.temp * 10))
		self._watchSlider(self.tempSlider)
		self.tempSlider.valueChanged.connect(lambda v: self.setTemperature(v / 10.0, fromSlider=True))
		row.addWidget(self.tempSlider, 1)
		self.tempSpin = QDoubleSpinBox()
		self.tempSpin.setDecimals(1)
		self.tempSpin.setSingleStep(0.5)
		self.tempSpin.setKeyboardTracking(False)
		self.tempSpin.valueChanged.connect(lambda v: self.setTemperature(toC(v) if self.fahrenheit else v, fromSpin=True))
		row.addWidget(self.tempSpin)
		self.unitC, self.unitF = QRadioButton('°C'), QRadioButton('°F')
		self.unitC.setChecked(True)
		self.unitF.toggled.connect(self._unitChanged)
		row.addWidget(self.unitC)
		row.addWidget(self.unitF)
		self.play = QPushButton('Play')
		self.play.setCheckable(True)
		self.play.toggled.connect(self._playToggled)
		row.addWidget(self.play)
		self.nowCheck = QCheckBox('Clock')
		self.nowCheck.setToolTip('Show the real time, ticking')
		self.nowCheck.toggled.connect(self._nowToggled)
		row.addWidget(self.nowCheck)
		self.animateCheck = QCheckBox('Animate')
		self.animateCheck.setChecked(True)
		self.animateCheck.setToolTip('Let the crust flow and the goo churn (eight pictures; off draws one still)')
		self.animateCheck.toggled.connect(lambda _: self._schedule())
		row.addWidget(self.animateCheck)
		box.addLayout(row)
		self._syncTempUi()
		wrapper = QHBoxLayout()
		wrapper.addLayout(box)
		return wrapper

	def _thumbRow(self) -> QWidget:
		holder = QWidget()
		row = QHBoxLayout(holder)
		row.setContentsMargins(0, 0, 0, 0)
		row.setSpacing(4)
		self.thumbs: list[Thumb] = []
		self.thumbCaptions: list[QLabel] = []
		for temp in THUMB_TEMPS:
			cell = QVBoxLayout()
			thumb = Thumb(float(temp))
			thumb.clicked.connect(lambda t: self.setTemperature(t))
			caption = QLabel()
			caption.setAlignment(Qt.AlignmentFlag.AlignCenter)
			cell.addWidget(thumb, 1)
			cell.addWidget(caption)
			row.addLayout(cell, 1)
			self.thumbs.append(thumb)
			self.thumbCaptions.append(caption)
		self._captionThumbs()
		holder.setMaximumHeight(130)
		return holder

	def _groupTab(self, group: str, fields: list) -> QWidget:
		page = QWidget()
		box = QVBoxLayout(page)
		for f in fields:
			meta = f.metadata
			row = QVBoxLayout()
			title = QLabel(meta['label'])
			title.setToolTip(meta.get('note') or '')
			kind = meta['kind']
			value = getattr(self.spec, f.name)
			if kind in ('float', 'int', 'optfloat'):
				widget = NumberRow(meta, value, integer=kind == 'int', optional=kind == 'optfloat')
			elif kind == 'colour':
				widget = ColourRow(value)
			elif kind == 'stops':
				widget = StopsRow(meta, value)
			else:
				continue
			widget.setToolTip(meta.get('note') or '')
			widget.changed.connect(lambda v, name=f.name: self._specChanged(name, v))
			if isinstance(widget, NumberRow):
				self._watchSlider(widget.slider)
			self._controls[f.name] = widget
			if kind in ('float', 'int', 'optfloat'):
				line = QHBoxLayout()
				title.setMinimumWidth(150)
				line.addWidget(title)
				line.addWidget(widget, 1)
				row.addLayout(line)
			else:
				row.addWidget(title)
				row.addWidget(widget)
			box.addLayout(row)
		box.addStretch(1)
		reset = QPushButton(f'Reset {group}')
		reset.clicked.connect(lambda: self.resetGroup(group))
		box.addWidget(reset, 0, Qt.AlignmentFlag.AlignLeft)
		area = QScrollArea()
		area.setWidgetResizable(True)
		area.setFrameShape(QFrame.Shape.NoFrame)
		area.setWidget(page)
		return area

	def _gooTab(self) -> QWidget:
		page = QWidget()
		box = QVBoxLayout(page)
		self.baseControls: dict[str, NumberRow] = {}
		self.textEdit = QLineEdit(self.base['text'])
		self.textEdit.textEdited.connect(self._textEdited)
		box.addWidget(QLabel('Text'))
		box.addWidget(self.textEdit)
		for key, label, lo, hi, step in (('wght', 'Weight (wght)', 100, 900, 10), ('rond', 'Roundness (ROND)', 0, 100, 1), ('tracking', 'Tracking', -0.1, 0.3, 0.005),
		                                  ('depth', 'Depth', 0.0, 0.1, 0.0025), ('spread', 'Spread', 0.0, 0.1, 0.0025), ('rim', 'Rim', 0.0, 1.0, 0.01),
		                                  ('dome', 'Dome', 0.0, 0.5, 0.005), ('orbit', 'Orbit', 0.0, 1.5, 0.01), ('orbitRadius', 'Orbit radius', 0.0, 3.0, 0.05)):
			row = NumberRow({'min': lo, 'max': hi, 'step': step}, self.base[key], integer=key in ('wght', 'rond'))
			row.changed.connect(lambda v, key=key: self._baseChanged(key, v))
			self._watchSlider(row.slider)
			self.baseControls[key] = row
			line = QHBoxLayout()
			name = QLabel(label)
			name.setMinimumWidth(150)
			line.addWidget(name)
			line.addWidget(row, 1)
			box.addLayout(line)
		ground = QHBoxLayout()
		ground.addWidget(QLabel('Ground'))
		self.groundButtons = {}
		for name in GROUNDS:
			button = QRadioButton(name)
			button.setChecked(name == self.base['ground'])
			button.toggled.connect(lambda on, name=name: on and self._groundChanged(name))
			self.groundButtons[name] = button
			ground.addWidget(button)
		ground.addStretch(1)
		box.addLayout(ground)
		box.addStretch(1)
		return page

	# -- state --

	def _watchSlider(self, slider: QSlider):
		slider.sliderPressed.connect(self._press)
		slider.sliderReleased.connect(self._release)

	def _press(self):
		self._dragging += 1

	def _release(self):
		self._dragging = max(0, self._dragging - 1)
		self.applyTimer.start(ANIMATED_SETTLE_MS if self.animateCheck.isChecked() else SETTLE_MS)
		self._scheduleThumbs()

	def _specChanged(self, name: str, value):
		self.spec = dataclasses.replace(self.spec, **{name: value})
		self._schedule()
		self._scheduleThumbs()

	def _baseChanged(self, key: str, value):
		self.base[key] = value
		if key in ('wght', 'rond', 'tracking'):
			for stage in (self.main, self.small):
				stage.setFont(int(self.base['wght']), int(self.base['rond']), float(self.base['tracking']))
		self._schedule()
		self._scheduleThumbs()

	def _groundChanged(self, name: str):
		self.base['ground'] = name
		for stage in (self.main, self.small):
			stage.setGround(name)
		self._schedule()
		self._scheduleThumbs()

	def _textEdited(self, text: str):
		if text.strip():
			self.base['text'] = text
			self.main.label.textBox.value = text
			self._schedule()

	def _tickClock(self):
		text = datetime.now().strftime('%-I:%M')
		self.textEdit.setText(text)
		if self.base['text'] != text:
			self.base['text'] = text
			self.main.label.textBox.value = text

	def _nowToggled(self, on: bool):
		self.textEdit.setEnabled(not on)
		if on:
			self._tickClock()
			self.clockTimer.start()
		else:
			self.clockTimer.stop()

	def setTemperature(self, celsius: float, fromSlider: bool = False, fromSpin: bool = False):
		celsius = max(-90.0, min(70.0, float(celsius)))
		self.temp = celsius
		if not fromSlider:
			self.tempSlider.blockSignals(True)
			self.tempSlider.setValue(int(round(max(T_MIN, min(T_MAX, celsius)) * 10)))
			self.tempSlider.blockSignals(False)
		if not fromSpin:
			self._syncTempUi()
		self._readout()
		self._schedule()

	def _syncTempUi(self):
		shown = toF(self.temp) if self.fahrenheit else self.temp
		low, high = (toF(-90), toF(70)) if self.fahrenheit else (-90, 70)
		self.tempSpin.blockSignals(True)
		self.tempSpin.setRange(low, high)
		self.tempSpin.setValue(shown)
		self.tempSpin.setSuffix(' °F' if self.fahrenheit else ' °C')
		self.tempSpin.blockSignals(False)
		self._readout()

	def _readout(self):
		low, high = self._band()
		h = thermal.heat(self.spec, self.temp, low, high)
		kind = 'comfortable' if h == 0 else (f'lava {h:.2f}' if h > 0 else f'frost {-h:.2f}')
		self.big.setText(f'{self.temp:.1f} °C  ·  {toF(self.temp):.1f} °F  ·  {kind}   (comfort {low:g} to {high:g} °C)')

	def _band(self) -> tuple[float, float]:
		low, high = thermal.comfortBand()
		return (self.spec.comfortLow if self.spec.comfortLow is not None else low, self.spec.comfortHigh if self.spec.comfortHigh is not None else high)

	def _unitChanged(self, fahrenheit: bool):
		self.fahrenheit = fahrenheit
		self._syncTempUi()
		self._captionThumbs()

	def _captionThumbs(self):
		for thumb, caption in zip(self.thumbs, self.thumbCaptions):
			caption.setText(f'{toF(thumb.temp):.0f} °F' if self.fahrenheit else f'{thumb.temp:.0f} °C')

	def _playToggled(self, on: bool):
		self.play.setText('Stop' if on else 'Play')
		if on:
			self.playTimer.start()
		else:
			self.playTimer.stop()
			self._schedule()

	def _playStep(self):
		t = self.temp + self._playDir * 0.6
		if t >= T_MAX or t <= T_MIN:
			self._playDir = -self._playDir
			t = max(T_MIN, min(T_MAX, t))
		self.setTemperature(t)

	def loadPreset(self, name: str):
		self.spec = dataclasses.replace(ThermalSpec(), **PRESETS[name])
		self._pushSpec()
		self._schedule()
		self._scheduleThumbs()
		self.status.setText(f'Preset {name}')

	def resetGroup(self, group: str):
		defaults = ThermalSpec()
		self.spec = dataclasses.replace(self.spec, **{f.name: getattr(defaults, f.name) for f in thermal.groups()[group]})
		self._pushSpec()
		self._schedule()
		self._scheduleThumbs()

	def _pushSpec(self):
		for name, widget in self._controls.items():
			widget.set(getattr(self.spec, name))
		self._readout()

	# -- building the goo --

	def _applyBase(self):
		for stage in (self.main, self.small):
			stage.setGround(self.base['ground'])
			stage.setFont(int(self.base['wght']), int(self.base['rond']), float(self.base['tracking']))
			stage.label.textBox.value = self.base['text']
			stage.label.color = Color(self.base['color'])
		self.main.label.changeAnimation = ChangeSpec(self.base['change'], 0.9)

	def effectDict(self, temp: float, orbit: bool = True, still: bool = False, supersample: int = 2) -> dict:
		"""The `text-effect` a dashboard would hold for this temperature."""
		effect = {'style': 'goo', 'depth': self.base['depth'], 'spread': self.base['spread'], 'rim': self.base['rim'], 'dome': self.base['dome']}
		if orbit and self.base['orbit'] > 0:
			effect['orbit'] = self.base['orbit']
			if self.base['orbitRadius'] > 0:
				effect['orbit-radius'] = self.base['orbitRadius']
		if supersample != 2:
			effect['supersample'] = supersample
		effect['thermal'] = thermal.ThermalSetting(temp, self.spec).encode()
		return effect

	def _schedule(self):
		if not self._closed:
			self.applyTimer.start(SETTLE_MS)

	def _apply(self):
		if self._closed:
			return
		dragging = bool(self._dragging) or self.playTimer.isActive()
		still = dragging or not self.animateCheck.isChecked()
		started = time.perf_counter()
		self.rendered = self.setEffect(self.main, self.temp, still=still, supersample=1 if dragging else 2)
		self._lastMs = (time.perf_counter() - started) * 1000.0
		self._status(still, dragging)
		self._readout()

	def setEffect(self, stage: Stage, temp: float, orbit: bool = True, still: bool = True, supersample: int = 2) -> str:
		"""Put the goo for `temp` on `stage`; returns an error text, or ''."""
		from LevityDash.lib.ui.frontends.PySide import googpu
		googpu.lastTimings.clear()
		try:
			effect = text_effect.parse(self.effectDict(temp, orbit=orbit, supersample=supersample))
		except ValueError as error:
			return str(error)
		stage.label.textBox._thermalStill = still
		stage.label.textEffect = (effect,)
		QApplication.processEvents()
		return ''

	def _status(self, still: bool, dragging: bool):
		from LevityDash.lib.ui.frontends.PySide import googpu
		layer = self.main.label.textBox._effectLayers[0] if self.main.label.textBox._effectLayers else None
		if self.rendered:
			self.status.setText(f'Error: {self.rendered}')
			return
		if googpu.lastTimings:
			path = f'GPU ({googpu.lastTimings["total"]:.0f} ms of it)'
		elif layer is not None and layer._thermal is not None:
			path = 'CPU (thermal overlay)' + (', still' if still else ', animated') + (', half detail' if dragging else '')
		else:
			path = 'CPU'
		self._lastPath = path
		stamp = datetime.now().strftime('%-I:%M:%S')
		self.status.setText(f'Ready · {self._lastMs:.0f} ms · {path} · {self.temp:.1f} °C · {stamp}')

	# -- the little previews, one per event so the window stays alive --

	def _scheduleThumbs(self):
		if self._thumbsOn and not self._closed:
			self.thumbTimer.start()

	def _startThumbs(self):
		if self._dragging or self.playTimer.isActive():
			self.thumbTimer.start()
			return
		self._thumbQueue = list(range(len(self.thumbs)))
		QTimer.singleShot(0, self._nextThumb)

	def _nextThumb(self):
		if self._closed or not self._thumbQueue:
			return
		if self._dragging:
			self._thumbQueue = []
			self._scheduleThumbs()
			return
		index = self._thumbQueue.pop(0)
		thumb = self.thumbs[index]
		if not self.setEffect(self.small, thumb.temp, orbit=False, still=True):
			image = self.small.render(1.0)
			thumb.setPixmap(QPixmap.fromImage(image).scaled(thumb.size(), Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))
		QTimer.singleShot(0, self._nextThumb)

	# -- output --

	def labelItem(self) -> dict:
		item = {'type': 'text', 'text': self.base['text'], 'font': self.base['font']}
		axes = {'wght': int(self.base['wght']), 'ROND': int(self.base['rond'])}
		axes['fallback'] = dict(axes)
		item['font-axes'] = axes
		if self.base['tracking']:
			item['tracking'] = self.base['tracking']
		item['color'] = self.base['color']
		item['geometry'] = {'x': '4%', 'y': '4%', 'width': '92%', 'height': '92%'}
		item['text-effect'] = text_effect.parse(self.effectDict(self.temp)).encode()
		item['change-animation'] = ChangeSpec(self.base['change'], 0.9).encode()
		return item

	def exportYaml(self) -> str:
		document = {'background': dict(GROUNDS[self.base['ground']]), 'items': [self.labelItem()]}
		header = ('# Made with the thermal goo lab (devtools/thermal_lab.py).\n'
		          '# `thermal.temperature` is a number in °C today; only what differs from the defaults is written.\n')
		return header + yaml.safe_dump(document, sort_keys=False, allow_unicode=True, default_flow_style=None)

	def copyYaml(self):
		text = self.exportYaml()
		QApplication.clipboard().setText(text)
		self.status.setText(f'Copied {len(text.splitlines())} lines of YAML to the clipboard')

	def saveYaml(self):
		name, _ = QFileDialog.getSaveFileName(self, 'Save the label as', 'thermal-goo.levity', 'Levity (*.levity)')
		if name:
			Path(name).write_text(self.exportYaml(), encoding='utf-8')
			self.status.setText(f'Saved {name}')

	def grabMain(self, scale: float = 2.0, temp: float = None) -> QImage:
		"""The stage in full detail and still, at `scale` times its size: the view is zoomed and the goo's pixel cap lifted
		while it is built, so the picture is made at that size and not stretched."""
		from PySide6.QtGui import QTransform
		box = self.main.label.textBox
		savedCap, savedAsync, savedTransform = fx.MAX_GOO_PIXELS, box._effectAsync, self.preview.transform()
		fx.MAX_GOO_PIXELS, box._effectAsync = int(savedCap * scale * scale * 1.2), False
		self.preview.setTransform(QTransform.fromScale(scale, scale))
		try:
			self.setEffect(self.main, self.temp if temp is None else temp, still=True)
			return self.main.render(scale)
		finally:
			fx.MAX_GOO_PIXELS, box._effectAsync = savedCap, savedAsync
			self.preview.setTransform(savedTransform)

	def savePng(self):
		name, _ = QFileDialog.getSaveFileName(self, 'Save the preview as', 'thermal-goo.png', 'PNG (*.png)')
		if name:
			image = self.grabMain(2.0)
			self.status.setText(f'Saved {name} at {image.width()}x{image.height()} (2x, full colour)' if image.save(name, 'PNG') else f'Could not write {name}')
			self._apply()

	def filmstripImage(self, temps=None, columns: int = 3, scale: float = 1.0) -> QImage:
		"""The thermometer sweep as a grid of frames, each captioned with its temperature (°C and °F)."""
		temps = list(temps) if temps is not None else [T_MIN + i * (T_MAX - T_MIN) / 8 for i in range(9)]
		cell = (self._stageSize[0] // 2, self._stageSize[1] // 2)
		stage = Stage(cell, QGraphicsView())
		stage.setGround(self.base['ground'])
		stage.setFont(int(self.base['wght']), int(self.base['rond']), float(self.base['tracking']))
		stage.label.textBox.value = self.base['text']
		stage.label.color = Color(self.base['color'])
		rows = math.ceil(len(temps) / columns)
		cw, ch, cap = round(cell[0] * scale), round(cell[1] * scale), 26
		sheet = QImage(cw * columns, (ch + cap) * rows, QImage.Format.Format_ARGB32)
		sheet.fill(QColor('#10131a'))
		p = QPainter(sheet)
		p.setPen(QColor('#dfe6f2'))
		for i, t in enumerate(temps):
			self.setEffect(stage, t, orbit=False, still=True)
			x, y = (i % columns) * cw, (i // columns) * (ch + cap)
			p.drawImage(x, y, stage.render(scale))
			low, high = self._band()
			h = thermal.heat(self.spec, t, low, high)
			p.drawText(QRectF(x, y + ch, cw, cap), Qt.AlignmentFlag.AlignCenter, f'{t:.0f} °C  ·  {toF(t):.0f} °F  ·  heat {h:+.2f}')
		p.end()
		return sheet

	def saveFilmstrip(self):
		name, _ = QFileDialog.getSaveFileName(self, 'Save the filmstrip as', 'thermal-filmstrip.png', 'PNG (*.png)')
		if name:
			image = self.filmstripImage(scale=1.0)
			self.status.setText(f'Saved {name} ({image.width()}x{image.height()})' if image.save(name, 'PNG') else f'Could not write {name}')

	# -- life --

	def closeEvent(self, event):
		self.shutdown()
		super().closeEvent(event)

	def shutdown(self):
		if self._closed:
			return
		self._closed = True
		for timer in (self.applyTimer, self.thumbTimer, self.playTimer, self.clockTimer, self.rebuildTimer):
			timer.stop()
		lightlib.override(None)


# Section: program

def main(argv=None) -> int:
	parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
	parser.add_argument('--stage', default='%dx%d' % STAGE, help='the preview size in pixels (default %dx%d)' % STAGE)
	args = parser.parse_args(argv)
	size = STAGE
	if 'x' in args.stage:
		w, h = args.stage.lower().split('x', 1)
		size = (max(160, int(w)), max(120, int(h)))
	app = QApplication.instance() or QApplication(sys.argv)
	app.setStyle('Fusion')
	window = ThermalLab(stage=size)
	window.show()
	app.lastWindowClosed.connect(app.quit)
	signal.signal(signal.SIGTERM, lambda *_: app.quit())
	signal.signal(signal.SIGINT, lambda *_: app.quit())
	wake = QTimer()
	wake.start(200)
	wake.timeout.connect(lambda: None)
	return app.exec()


if __name__ == '__main__':
	raise SystemExit(main())
